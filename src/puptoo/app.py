import json
import os
import signal
from collections.abc import Callable
from contextlib import AbstractContextManager
from functools import partial
from time import time
from typing import TYPE_CHECKING, cast

from confluent_kafka import Consumer, KafkaException, Message, Producer
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Span, SpanKind, Tracer
from prometheus_client import Summary, start_http_server
from redis import Redis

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

if TYPE_CHECKING:
    from .handlers.rhsm import RHSMHandler

CONSUMER_WAIT_TIME = Summary(
    "puptoo_consumer_wait_time", "Time spent waiting on consumer iteration"
)
_RECORD_LOG_CONTEXT: str = (
    "[topic=%(topic)s partition=%(partition)s offset=%(offset)s "
    "org_id=%(org_id)s request_id=%(request_id)s trigger=%(trigger)s]"
)

logger = puptoo_logging.initialize_logging()
tracer: Tracer = get_tracer(__name__)


def start_prometheus():
    start_http_server(config.PROMETHEUS_PORT)


def get_extra(
    account: object = "unknown",
    org_id: object = "unknown",
    request_id: object = "unknown",
) -> dict[str, object]:
    threadctx.request_id = request_id
    threadctx.account = account
    threadctx.org_id = org_id
    return {"account": account, "org_id": org_id, "request_id": request_id}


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


def _message_span(
    topic: str | None, parent_ctx: Context | None
) -> AbstractContextManager[Span]:
    attributes = {
        "messaging.system": "kafka",
        "messaging.operation": "process",
    }
    if topic is not None:
        attributes["messaging.destination.name"] = topic
    return tracer.start_as_current_span(
        "puptoo.handle_message",
        kind=SpanKind.CONSUMER,
        context=parent_ctx,
        attributes=attributes,
    )


def _decode_message_payload(msg: Message) -> dict[str, object]:
    value = msg.value()
    if value is None:
        raise ValueError("Kafka record has no value")
    payload: object = json.loads(value.decode("utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("Kafka record must be a JSON object")
    return payload


def _handle_announce_message(
    msg: Message, extra: dict[str, object], *, redis: Redis | None
) -> None:
    service_header = cast(bytes | None, dict(msg.headers() or []).get("service"))
    if not service_header:
        logger.info("Received message with no 'service' header; skipping")
        return

    service: str = service_header.decode("utf-8")
    logger.info("Received message with service header: %s", service)
    handler = get_handler(service) if service != "rhsm" else None
    if not handler:
        logger.info("No handler registered for service '%s'; skipping message", service)
        return

    logger.info("Handler found for service '%s': %s", service, type(handler).__name__)
    parent_ctx: Context | None = extract_context_from_kafka_message(msg)
    payload = _decode_message_payload(msg)
    extra.update(
        get_extra(
            payload.get("account"), payload.get("org_id"), payload.get("request_id")
        )
    )
    extra["service"] = service
    logger.info(
        "Processing message [request_id=%s org_id=%s account=%s service=%s]",
        extra["request_id"],
        extra["org_id"],
        extra["account"],
        service,
    )
    threadctx.service = service
    with _message_span(msg.topic(), parent_ctx) as span:
        try:
            with tracer.start_as_current_span("puptoo.redis_retry_check"):
                logger.info(
                    "Checking retry count for request_id=%s", extra["request_id"]
                )
                handle_retries(redis, extra["request_id"])
            handler.handle(payload, service, extra, send_message=send_message)
            logger.info(
                "Finished handling message [request_id=%s service=%s]",
                extra["request_id"],
                service,
            )
        except Exception as exc:
            span.set_status(trace.StatusCode.ERROR, str(exc))
            span.record_exception(exc)
            raise


def _handle_rhsm_message(msg: Message, extra: dict[str, object]) -> None:
    topic = msg.topic()
    extra.update(
        service="rhsm",
        topic=topic,
        partition=msg.partition(),
        offset=msg.offset(),
        trigger="unknown",
    )
    try:
        payload = _decode_message_payload(msg)
        metadata: object = payload.get("platform_metadata")
        request_id: object = (
            metadata.get("request_id") if isinstance(metadata, dict) else None
        )
        invalid_fields: list[str] = []
        for field, value in (
            ("org_id", payload.get("org_id")),
            ("request_id", request_id),
            ("trigger", payload.get("trigger")),
        ):
            if isinstance(value, str) and value.strip():
                extra[field] = value
            else:
                invalid_fields.append(field)
        get_extra(org_id=extra["org_id"], request_id=extra["request_id"])
        if invalid_fields:
            raise ValueError(
                "RHSM envelope fields must be non-blank strings: "
                + ", ".join(invalid_fields)
            )

        handler = cast("RHSMHandler | None", get_handler("rhsm"))
        if handler is None:
            raise RuntimeError("No handler available for the RHSM topic")
        try:
            parent_ctx: Context | None = extract_context_from_kafka_message(msg)
        except UnicodeDecodeError:
            # Optional trace headers must not prevent RHSM record handling.
            parent_ctx = None
        with _message_span(topic, parent_ctx):
            handler.handle(payload, "rhsm", extra, send_message=None)
    except Exception:
        logger.exception(
            "Failed to process RHSM record " + _RECORD_LOG_CONTEXT,
            extra,
            extra=extra,
        )


def _commit_record(
    consumer: Consumer,
    msg: Message,
    extra: dict[str, object],
    *,
    asynchronous: bool,
) -> None:
    try:
        if asynchronous:
            consumer.commit(message=msg, asynchronous=True)
            return
        for partition in consumer.commit(message=msg, asynchronous=False):
            if partition.error is not None:
                raise KafkaException(partition.error)
    except KafkaException:
        log_extra: dict[str, object] = {
            "trigger": "unknown",
            **extra,
            "topic": msg.topic(),
            "partition": msg.partition(),
            "offset": msg.offset(),
        }
        logger.exception(
            "Failed to commit Kafka record " + _RECORD_LOG_CONTEXT,
            log_extra,
            extra=log_extra,
        )


signal.signal(signal.SIGTERM, handle_signal)
signal.signal(signal.SIGINT, handle_signal)


def main() -> None:
    enabled_handlers: set[str] = set(config.ENABLED_HANDLERS or ())
    rhsm_only: bool = "rhsm" in enabled_handlers
    topic: str = config.RHSM_TOPIC if rhsm_only else config.ANNOUNCE_TOPIC
    if rhsm_only:
        if len(enabled_handlers) > 1:
            raise SystemExit(
                "ENABLED_HANDLERS=rhsm cannot be combined with other handlers"
            )
        # A caret starts a Kafka subscription pattern rather than a literal topic.
        if not topic or topic != topic.strip() or topic.startswith("^"):
            raise SystemExit("RHSM_TOPIC must name a single Kafka topic")
        if topic == config.ANNOUNCE_TOPIC:
            raise SystemExit("RHSM_TOPIC and ANNOUNCE_TOPIC must differ")
    # A background commit can advance a polled RHSM offset before handling finishes.
    auto_commit: bool = config.KAFKA_AUTO_COMMIT and not rhsm_only

    try:
        logger.info("Starting Puptoo Service")

        init_otel(
            service_name=config.APP_NAME,
            service_version=config.get_build_version(),
        )
        instrument_outbound_http()

        config.log_config()

        write_kafka_cert()

        consumer = consume.init_consumer(topic, auto_commit=auto_commit)
        logger.info("Kafka consumer initialized")
        producer: Producer | None = None
        handle_message: Callable[[Message, dict[str, object]], None]
        if rhsm_only:
            # The RHSM skeleton does not publish records yet.
            handle_message = _handle_rhsm_message
        else:
            producer = instrument_kafka_producer(init_producer())
            produce_mod.producer = producer
            logger.info("Kafka producer initialized")
            redis: Redis | None = None
            if config.DISABLE_REDIS:
                logger.info("Redis retry tracking is disabled for this consumer")
            else:
                redis = redis_client()
                logger.info(
                    "Redis client connected to %s:%s",
                    config.REDIS_HOST,
                    config.REDIS_PORT,
                )
            handle_message = partial(_handle_announce_message, redis=redis)

        if not config.DISABLE_PROMETHEUS:
            logger.info("Starting Puptoo Prometheus Server")
            start_prometheus()

        logger.info("Entering main consumer loop")
        start = time()
        while running:
            extra = get_extra()
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            error = msg.error()
            if error:
                location: dict[str, str | int | None] = {
                    "topic": msg.topic(),
                    "partition": msg.partition(),
                    "offset": msg.offset(),
                }
                logger.error(
                    "Consumer error: %(error)s [topic=%(topic)s "
                    "partition=%(partition)s offset=%(offset)s]",
                    {**location, "error": error},
                    extra=location,
                )
                metrics.kafka_consume_msg_failure_count.labels(config.APP_NAME).inc()
                # Poll errors can describe a batch or a consumer failure, so leave
                # offsets uncommitted and let the pod restart.
                logger.error(
                    "Puptoo exiting on kafka consumer poll error to let the pod be recreated!"
                )
                os._exit(os.EX_SOFTWARE)

            now = time()
            CONSUMER_WAIT_TIME.observe(now - start)
            start = now

            should_commit: bool = not auto_commit
            try:
                metrics.kafka_consume_msg_count.labels(config.APP_NAME).inc()
                handle_message(msg, extra)
            except Exception:
                logger.exception("An error occurred during message processing")
                should_commit = True
            finally:
                if producer is not None:
                    producer.flush()
            if should_commit:
                _commit_record(consumer, msg, extra, asynchronous=not rhsm_only)

        get_extra()
        logger.info("Shutdown signal received; closing Kafka consumer")
        consumer.close()
        if producer is not None:
            producer.flush()
    except Exception:
        logger.exception("Puptoo failed with Error")


if __name__ == "__main__":
    main()
