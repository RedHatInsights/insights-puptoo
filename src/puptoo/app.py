import json
import os
import signal
from time import time
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import SpanKind
from prometheus_client import Summary, start_http_server
from redis import Redis
from redis.exceptions import RedisError

from .exceptions import RetryExhaustedException
from .handlers import get_handler
from .mq import consume
from .mq import produce as produce_mod
from .mq.auth import write_kafka_cert
from .mq.produce import init_producer, send_message
from .telemetry import (
    extract_context_from_kafka_message,
    get_tracer,
    init_otel,
    instrument_kafka_producer,
    instrument_outbound_http,
)
from .utils import config, metrics, puptoo_logging
from .utils.puptoo_logging import threadctx

CONSUMER_WAIT_TIME = Summary(
    "puptoo_consumer_wait_time", "Time spent waiting on consumer iteration"
)

logger = puptoo_logging.initialize_logging()
tracer = get_tracer(__name__)


def start_prometheus():
    start_http_server(config.PROMETHEUS_PORT)


def get_extra(
    account: str | None = "unknown",
    org_id: str | None = "unknown",
    request_id: str | None = "unknown",
) -> dict[str, str | None]:
    threadctx.request_id = request_id
    threadctx.account = account
    threadctx.org_id = org_id
    return {"account": account, "org_id": org_id, "request_id": request_id}


def _get_rhsm_extra(payload: dict[str, Any]) -> dict[str, str | None]:
    metadata = payload.get("platform_metadata")
    request_id = metadata.get("request_id") if isinstance(metadata, dict) else None
    org_id = payload.get("org_id")
    trigger = payload.get("trigger")
    extra = get_extra(
        org_id=org_id if isinstance(org_id, str) else None,
        request_id=request_id if isinstance(request_id, str) else None,
    )
    extra["trigger"] = trigger if isinstance(trigger, str) else None
    return extra


running = True


def handle_signal(signal, frame):
    global running
    running = False


def redis_client():
    return Redis(
        host=config.REDIS_HOST,
        port=config.REDIS_PORT,
        password=config.REDIS_PASSWORD,
        ssl=config.REDIS_SSL,
    )


def handle_retries(redis, request_id):
    if redis is None:
        return
    count = redis.get(request_id)
    if not count:
        count = 0
    if int(count) == 3:
        raise RetryExhaustedException(
            f"Message process attempts exceeded for request_id: {request_id}"
        )
    else:
        count = int(count) + 1
        redis.set(request_id, count, ex=3600)


signal.signal(signal.SIGTERM, handle_signal)
signal.signal(signal.SIGINT, handle_signal)


def main():
    try:
        logger.info("Starting Puptoo Service")

        init_otel(
            service_name=config.APP_NAME,
            service_version=config.get_build_version(),
        )
        instrument_outbound_http()

        config.log_config()

        write_kafka_cert()

        rhsm_only = config.RHSM_ONLY
        consumer = consume.init_consumer()
        logger.info("Kafka consumer initialized")
        producer = instrument_kafka_producer(init_producer())
        produce_mod.producer = producer
        logger.info("Kafka producer initialized")
        if config.DISABLE_REDIS:
            logger.info("Redis is disabled; retry tracking will be skipped")
            redis = None
        else:
            redis = redis_client()
            logger.info(
                "Redis client connected to %s:%s", config.REDIS_HOST, config.REDIS_PORT
            )

        if not config.DISABLE_PROMETHEUS:
            logger.info("Starting Puptoo Prometheus Server")
            start_prometheus()

        logger.info("Entering main consumer loop")
        start = time()
        while running:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                logger.error(
                    "Consumer error: %s [topic=%s partition=%s offset=%s]",
                    msg.error(),
                    msg.topic(),
                    msg.partition(),
                    msg.offset(),
                )
                metrics.kafka_consume_msg_failure_count.labels(config.APP_NAME).inc()
                # Known kafka msg error that pod exiting for: SESSTMOUT, MAXPOLL
                logger.error(
                    "Puptoo exiting on kafka consumer poll error to let the pod be recreated!"
                )
                os._exit(os.EX_SOFTWARE)

            now = time()
            CONSUMER_WAIT_TIME.observe(now - start)
            start = now
            extra = {}
            try:
                if rhsm_only:
                    service = "rhsm"
                    # Reset the previous record's log context before decoding.
                    extra = get_extra()
                    extra["service"] = service
                else:
                    service_header = dict(msg.headers() or []).get("service")
                    service = service_header.decode("utf-8") if service_header else None
                metrics.kafka_consume_msg_count.labels(config.APP_NAME).inc()
                if not service:
                    logger.info("Received message with no 'service' header; skipping")
                    continue
                if not rhsm_only:
                    logger.info("Received message with service header: %s", service)
                handler = get_handler(service)
                if not handler:
                    logger.info(
                        "No handler registered for service '%s'; skipping message",
                        service,
                    )
                    continue
                logger.info(
                    "Handler found for service '%s': %s",
                    service,
                    type(handler).__name__,
                )
                parent_ctx = extract_context_from_kafka_message(msg)
                payload = json.loads(msg.value().decode("utf-8"))
                if rhsm_only:
                    if not isinstance(payload, dict):
                        raise ValueError("RHSM record must be a JSON object")
                    extra.update(_get_rhsm_extra(payload))
                    request_id = extra["request_id"]
                    if request_id is None or not request_id.strip():
                        raise ValueError(
                            "RHSM record must have a non-empty platform_metadata.request_id"
                        )
                    logger.info(
                        "Received RHSM record [request_id=%s org_id=%s trigger=%s]",
                        extra["request_id"],
                        extra["org_id"],
                        extra["trigger"],
                        extra=extra,
                    )
                else:
                    extra = get_extra(
                        payload.get("account"),
                        payload.get("org_id"),
                        payload.get("request_id"),
                    )
                    logger.info(
                        "Processing message [request_id=%s org_id=%s account=%s service=%s]",
                        extra["request_id"],
                        extra["org_id"],
                        extra["account"],
                        service,
                    )
                extra["service"] = service
                threadctx.service = service
                with tracer.start_as_current_span(
                    "puptoo.handle_message",
                    kind=SpanKind.CONSUMER,
                    context=parent_ctx,
                    attributes={
                        "messaging.system": "kafka",
                        "messaging.destination.name": msg.topic(),
                        "messaging.operation": "process",
                    },
                ) as span:
                    try:
                        try:
                            with tracer.start_as_current_span(
                                "puptoo.redis_retry_check"
                            ):
                                logger.info(
                                    "Checking retry count for request_id=%s",
                                    extra["request_id"],
                                )
                                handle_retries(redis, extra["request_id"])
                        except RedisError:
                            logger.warning(
                                "Redis retry check failed; continuing without retry tracking "
                                "[request_id=%s topic=%s partition=%s offset=%s]",
                                extra["request_id"],
                                msg.topic(),
                                msg.partition(),
                                msg.offset(),
                                extra=extra,
                                exc_info=True,
                            )
                        handler.handle(
                            payload, service, extra, send_message=send_message
                        )
                        logger.info(
                            "Finished handling message [request_id=%s service=%s]",
                            extra["request_id"],
                            service,
                        )
                    except Exception as exc:
                        span.set_status(trace.StatusCode.ERROR, str(exc))
                        span.record_exception(exc)
                        raise
            except Exception:
                # With auto-commit enabled, the offset may be committed before this log.
                logger.exception(
                    "An error occurred during message processing [topic=%s partition=%s offset=%s]",
                    msg.topic(),
                    msg.partition(),
                    msg.offset(),
                    extra=extra,
                )
            finally:
                operation = "flush producer"
                try:
                    producer.flush()
                    if not config.KAFKA_AUTO_COMMIT:
                        operation = "commit consumer offsets"
                        consumer.commit()
                except Exception:
                    logger.exception(
                        "Failed to %s while finalizing Kafka record [topic=%s partition=%s offset=%s]",
                        operation,
                        msg.topic(),
                        msg.partition(),
                        msg.offset(),
                        extra=extra or puptoo_logging.NO_REQUEST_CONTEXT,
                    )
                    raise

        logger.info("Shutdown signal received; closing consumer and flushing producer")
        consumer.close()
        producer.flush()
    except Exception:
        logger.exception(
            "Puptoo failed with Error", extra=puptoo_logging.NO_REQUEST_CONTEXT
        )


if __name__ == "__main__":
    main()
