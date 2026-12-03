import json
from datetime import datetime
from unittest.mock import MagicMock, call, patch

import pytest
from confluent_kafka import KafkaError
from freezegun import freeze_time
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ReadOnlyError, RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from src.puptoo import app, telemetry
from src.puptoo.exceptions import (
    FailExtractException,
    FailUploadException,
    RetryExhaustedException,
)
from src.puptoo.handlers import _REGISTRY
from src.puptoo.handlers.base import FactsHandler, _get_staletime
from src.puptoo.utils.puptoo_logging import ContextualFilter, threadctx


@freeze_time("2019-7-23")
def test_get_staletime():
    dtz = datetime.fromtimestamp(1563944400).astimezone()
    assert _get_staletime() == dtz.isoformat()


def test_get_extra():

    expected = {"account": "123456", "org_id": "654321", "request_id": "abdc-1234"}
    assert expected == app.get_extra("123456", "654321", "abdc-1234")
    expected = {"account": "unknown", "org_id": "unknown", "request_id": "unknown"}
    assert expected == app.get_extra()


# --- handle_retries ---


def test_handle_retries_skips_when_redis_is_none():
    assert app.handle_retries(None, "req-1") is None


def test_handle_retries_increments_on_first_call():
    redis = MagicMock()
    redis.get.return_value = None
    app.handle_retries(redis, "req-1")
    redis.set.assert_called_once_with("req-1", 1, ex=3600)


def test_handle_retries_increments_existing_count():
    redis = MagicMock()
    redis.get.return_value = b"1"
    app.handle_retries(redis, "req-1")
    redis.set.assert_called_once_with("req-1", 2, ex=3600)


def test_handle_retries_raises_at_max_retries():
    redis = MagicMock()
    redis.get.return_value = b"3"
    with pytest.raises(RetryExhaustedException, match="req-1"):
        app.handle_retries(redis, "req-1")
    redis.set.assert_not_called()


# --- consume counter labeling ---


def _setup_consumer_one_shot(mock_consume, mock_msg):
    """Wire mock consumer to deliver exactly one message then stop the loop."""
    mock_consumer = MagicMock()
    mock_consume.init_consumer.return_value = mock_consumer

    def one_shot(timeout):
        app.running = False
        return mock_msg

    mock_consumer.poll.side_effect = one_shot
    return mock_consumer


@pytest.mark.parametrize(
    "scenario", ["success", "extraction", "validation", "optional_upload"]
)
def test_consumer_span_preserves_handled_failure(monkeypatch, scenario):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
    from opentelemetry.trace import StatusCode

    from src.puptoo.handlers import base

    class Handler(FactsHandler):
        def process(self, msg, extra):
            if scenario == "extraction":
                raise FailExtractException("extraction failed")
            profile = (
                {"yum_updates": {"pkg": "1.0"}} if scenario == "optional_upload" else {}
            )
            return {"fqdn": "host.example.com", "system_profile": profile}

        def build_hbi_messages(self, facts, msg):
            return [{"data": facts}]

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(app, "tracer", provider.get_tracer(__name__))
    config = MagicMock(
        RHSM_ONLY=False,
        DISABLE_REDIS=True,
        DISABLE_PROMETHEUS=True,
        KAFKA_AUTO_COMMIT=False,
        DISABLE_S3_UPLOAD=False,
        TRACKER_TOPIC="tracker",
        INVENTORY_TOPIC="inventory",
        VALIDATION_TOPIC="validation",
    )
    monkeypatch.setattr(app, "config", config)
    monkeypatch.setattr(base, "config", config)
    monkeypatch.setattr(
        base.validators,
        "validateCanonicalFacts",
        lambda facts: scenario != "validation",
    )
    monkeypatch.setattr(base, "_get_owner", lambda identity: None)
    monkeypatch.setattr(
        base,
        "upload_object",
        MagicMock(side_effect=FailUploadException("upload failed")),
    )
    for name in (
        "init_otel",
        "instrument_outbound_http",
        "write_kafka_cert",
        "init_producer",
        "instrument_kafka_producer",
        "send_message",
    ):
        monkeypatch.setattr(app, name, MagicMock())
    monkeypatch.setattr(app, "extract_context_from_kafka_message", lambda msg: None)
    monkeypatch.setattr(app, "get_handler", lambda service: Handler())
    monkeypatch.setattr(app, "consume", MagicMock())
    msg = MagicMock()
    msg.error.return_value = None
    msg.headers.return_value = [("service", b"advisor")]
    msg.topic.return_value = "resolved-announce"
    msg.value.return_value = b'{"metadata": {}, "org_id": "org", "request_id": "req", "b64_identity": "e30="}'
    consumer = _setup_consumer_one_shot(app.consume, msg)
    monkeypatch.setattr(app, "running", True)
    try:
        app.main()
        span = next(
            s
            for s in exporter.get_finished_spans()
            if s.name == "puptoo.handle_message"
        )
        failed = scenario in ("extraction", "validation")
        assert span.status.status_code == (
            StatusCode.ERROR if failed else StatusCode.UNSET
        )
        assert any(e.name == "exception" for e in span.events) == failed
        assert span.attributes["messaging.destination.name"] == "resolved-announce"
        topics = [call.args[0] for call in app.send_message.call_args_list]
        assert ("inventory" in topics) == (not failed)
        consumer.commit.assert_called_once_with()
    finally:
        provider.shutdown()


@patch("src.puptoo.app.get_handler", return_value=None)
@patch("src.puptoo.app.init_otel")
@patch("src.puptoo.app.instrument_outbound_http")
@patch("src.puptoo.app.instrument_kafka_producer", side_effect=lambda p: p)
@patch("src.puptoo.app.init_producer")
@patch("src.puptoo.app.write_kafka_cert")
@patch("src.puptoo.app.produce_mod")
@patch("src.puptoo.app.metrics")
@patch("src.puptoo.app.consume")
@patch("src.puptoo.app.config")
def test_consume_counter_labels_with_app_name_not_message_service(
    mock_config,
    mock_consume,
    mock_metrics,
    mock_produce_mod,
    mock_write_cert,
    mock_init_producer,
    mock_instrument,
    mock_outbound,
    mock_init_otel,
    mock_get_handler,
):
    """kafka_consume_msg_count must use APP_NAME (pod identity), not the
    Kafka message's service header. Both consumer groups receive every message,
    so labeling by message type would double-count every consume event."""
    mock_config.APP_NAME = "insights-puptoo"
    mock_config.RHSM_ONLY = False
    mock_config.DISABLE_REDIS = True
    mock_config.DISABLE_PROMETHEUS = True
    mock_config.KAFKA_AUTO_COMMIT = False

    # QPC message arriving at the advisor pod — header says "qpc"
    mock_msg = MagicMock()
    mock_msg.error.return_value = None
    mock_msg.headers.return_value = [("service", b"qpc")]

    counter_series = MagicMock()
    mock_metrics.kafka_consume_msg_count.labels.return_value = counter_series

    _setup_consumer_one_shot(mock_consume, mock_msg)
    app.running = True
    app.main()

    mock_metrics.kafka_consume_msg_count.labels.assert_called_once_with(
        "insights-puptoo"
    )
    counter_series.inc.assert_called_once()


@patch("src.puptoo.app.os")
@patch("src.puptoo.app.init_otel")
@patch("src.puptoo.app.instrument_outbound_http")
@patch("src.puptoo.app.instrument_kafka_producer", side_effect=lambda p: p)
@patch("src.puptoo.app.init_producer")
@patch("src.puptoo.app.write_kafka_cert")
@patch("src.puptoo.app.produce_mod")
@patch("src.puptoo.app.metrics")
@patch("src.puptoo.app.consume")
@patch("src.puptoo.app.config")
def test_consume_failure_counter_labels_with_app_name(
    mock_config,
    mock_consume,
    mock_metrics,
    mock_produce_mod,
    mock_write_cert,
    mock_init_producer,
    mock_instrument,
    mock_outbound,
    mock_init_otel,
    mock_os,
):
    """kafka_consume_msg_failure_count must also use APP_NAME, not message type."""
    mock_config.APP_NAME = "insights-puptoo"
    mock_config.DISABLE_REDIS = True
    mock_config.DISABLE_PROMETHEUS = True
    mock_config.KAFKA_AUTO_COMMIT = False
    mock_os._exit.side_effect = SystemExit

    mock_msg = MagicMock()
    mock_msg.error.return_value = KafkaError(KafkaError._ALL_BROKERS_DOWN)

    failure_series = MagicMock()
    mock_metrics.kafka_consume_msg_failure_count.labels.return_value = failure_series

    _setup_consumer_one_shot(mock_consume, mock_msg)
    app.running = True
    with pytest.raises(SystemExit):
        app.main()

    mock_metrics.kafka_consume_msg_failure_count.labels.assert_called_once_with(
        "insights-puptoo"
    )
    failure_series.inc.assert_called_once()


@pytest.fixture
def kafka_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[MagicMock, MagicMock, MagicMock]:
    consumer = MagicMock()
    producer = MagicMock()
    redis = MagicMock()
    redis.get.return_value = None
    monkeypatch.setattr(app.consume, "Consumer", MagicMock(return_value=consumer))
    monkeypatch.setattr(app, "init_producer", MagicMock(return_value=producer))
    monkeypatch.setattr(
        app, "instrument_kafka_producer", MagicMock(return_value=producer)
    )
    monkeypatch.setattr(app, "redis_client", MagicMock(return_value=redis))
    monkeypatch.setattr(telemetry, "OTEL_ENABLED", False)
    for name in ("init_otel", "instrument_outbound_http", "write_kafka_cert"):
        monkeypatch.setattr(app, name, MagicMock())
    monkeypatch.setattr(app.config, "DISABLE_PROMETHEUS", True)
    monkeypatch.setattr(app.config, "DISABLE_REDIS", False)
    monkeypatch.setattr(app.config, "KAFKA_AUTO_COMMIT", False)
    monkeypatch.setattr(app, "running", True)
    return consumer, producer, redis


def _kafka_record(
    topic: str,
    value: bytes | None,
    *,
    headers: list[tuple[str, bytes]] | None = None,
    offset: int = 12,
) -> MagicMock:
    record = MagicMock()
    record.error.return_value = None
    record.topic.return_value = topic
    record.partition.return_value = 3
    record.offset.return_value = offset
    record.headers.return_value = headers
    record.value.return_value = value
    return record


def _poll_records(consumer: MagicMock, *records: MagicMock) -> None:
    pending = iter(records)

    def poll(_timeout: float) -> MagicMock | None:
        record = next(pending, None)
        if record is None:
            app.running = False
        return record

    consumer.poll.side_effect = poll


@pytest.mark.parametrize(
    ("method", "operation"),
    [("flush", "flush producer"), ("commit", "commit consumer offsets")],
)
def test_finalization_failure_logs_current_record(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
    method: str,
    operation: str,
) -> None:
    consumer, producer, _ = kafka_clients
    monkeypatch.setattr(app.config, "RHSM_ONLY", False)
    for field in ("request_id", "account", "org_id"):
        monkeypatch.setattr(threadctx, field, f"previous-{field}", raising=False)
    monkeypatch.setattr(
        caplog.handler, "filters", [*caplog.handler.filters, ContextualFilter()]
    )
    topic = app.config.ANNOUNCE_TOPIC
    _poll_records(consumer, _kafka_record(topic, b"{}"))
    error = RuntimeError("Kafka finalization failed")
    if method == "flush":
        producer.flush.side_effect = error
    else:
        consumer.commit.side_effect = error

    app.main()

    expected = (
        f"Failed to {operation} while finalizing Kafka record "
        f"[topic={topic} partition=3 offset=12]"
    )
    for message in (expected, "Puptoo failed with Error"):
        failure = next(log for log in caplog.records if log.getMessage() == message)
        assert failure.exc_info is not None
        assert failure.exc_info[1] is error
        assert (failure.request_id, failure.account, failure.org_id) == (
            None,
            None,
            None,
        )
    consumer.poll.assert_called_once_with(1.0)
    producer.flush.assert_called_once_with()
    if method == "flush":
        consumer.commit.assert_not_called()
    else:
        consumer.commit.assert_called_once_with()


def test_auto_commit_still_flushes_without_manual_commit(
    monkeypatch: pytest.MonkeyPatch,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
) -> None:
    consumer, producer, _ = kafka_clients
    monkeypatch.setattr(app.config, "RHSM_ONLY", False)
    monkeypatch.setattr(app.config, "KAFKA_AUTO_COMMIT", True)
    _poll_records(consumer, _kafka_record(app.config.ANNOUNCE_TOPIC, b"{}"))

    app.main()

    assert producer.flush.call_args_list == [call(), call()]
    consumer.commit.assert_not_called()


@pytest.mark.parametrize("headers", [None, [("service", b"qpc")]])
def test_rhsm_consumer_routes_by_topic(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
    headers: list[tuple[str, bytes]] | None,
) -> None:
    consumer, producer, redis = kafka_clients
    topic = "resolved-rhsm"
    monkeypatch.setattr(app.config, "RHSM_ONLY", True)
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", ["rhsm"])
    monkeypatch.setattr(app.config, "RHSM_TOPIC", topic)
    tracer = MagicMock()
    monkeypatch.setattr(app, "tracer", tracer)
    handle = MagicMock()
    monkeypatch.setattr(_REGISTRY["rhsm"], "handle", handle)
    payload = {
        "platform_metadata": {"request_id": "rhsm-req"},
        "org_id": "org-1",
        "trigger": "created",
    }
    record = _kafka_record(topic, json.dumps(payload).encode("utf-8"), headers=headers)
    _poll_records(consumer, record)
    calls = MagicMock()
    calls.attach_mock(producer.flush, "flush")
    calls.attach_mock(consumer.commit, "commit")

    with caplog.at_level("INFO", logger=app.logger.name):
        app.main()

    consumer.subscribe.assert_called_once_with([topic])
    record.headers.assert_not_called()
    handle.assert_called_once_with(
        payload,
        "rhsm",
        {
            "account": "unknown",
            "org_id": "org-1",
            "request_id": "rhsm-req",
            "trigger": "created",
            "service": "rhsm",
        },
        send_message=app.send_message,
    )
    redis.get.assert_called_once_with("rhsm-req")
    assert calls.mock_calls == [call.flush(), call.commit(), call.flush()]
    assert (
        "Received RHSM record [request_id=rhsm-req org_id=org-1 trigger=created]"
        in caplog.messages
    )
    consumer_span = tracer.start_as_current_span.call_args_list[0]
    assert consumer_span.args == ("puptoo.handle_message",)
    assert consumer_span.kwargs["attributes"]["messaging.destination.name"] == topic


def test_announce_consumer_routes_by_header(
    monkeypatch: pytest.MonkeyPatch,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
) -> None:
    consumer, _, redis = kafka_clients
    monkeypatch.setattr(app.config, "RHSM_ONLY", False)
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", None)
    qpc_handle = MagicMock()
    rhsm_handle = MagicMock()
    monkeypatch.setattr(_REGISTRY["qpc"], "handle", qpc_handle)
    monkeypatch.setattr(_REGISTRY["rhsm"], "handle", rhsm_handle)
    topic = app.config.ANNOUNCE_TOPIC
    value = b'{"account": "acct", "org_id": "org-1", "request_id": "qpc-req"}'
    _poll_records(
        consumer,
        _kafka_record(topic, value, headers=[("service", b"rhsm")]),
        _kafka_record(topic, value, headers=[("service", b"qpc")]),
    )

    app.main()

    consumer.subscribe.assert_called_once_with([topic])
    rhsm_handle.assert_not_called()
    qpc_handle.assert_called_once_with(
        json.loads(value),
        "qpc",
        {
            "account": "acct",
            "org_id": "org-1",
            "request_id": "qpc-req",
            "service": "qpc",
        },
        send_message=app.send_message,
    )
    redis.get.assert_called_once_with("qpc-req")


@pytest.mark.parametrize(
    ("service", "value"),
    [
        ("qpc", b'{"request_id": "req-1"}'),
        ("rhsm", b'{"platform_metadata": {"request_id": "req-1"}}'),
    ],
)
def test_consumer_ignores_non_utf8_traceparent(
    monkeypatch: pytest.MonkeyPatch,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
    service: str,
    value: bytes,
) -> None:
    consumer, producer, _ = kafka_clients
    rhsm_only = service == "rhsm"
    monkeypatch.setattr(app.config, "RHSM_ONLY", rhsm_only)
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", [service])
    monkeypatch.setattr(telemetry, "OTEL_ENABLED", True)
    monkeypatch.setattr(telemetry, "OTEL_MQ_ENABLED", True)
    tracer = MagicMock()
    monkeypatch.setattr(app, "tracer", tracer)
    handle = MagicMock()
    monkeypatch.setattr(_REGISTRY[service], "handle", handle)

    topic = app.config.RHSM_TOPIC if rhsm_only else app.config.ANNOUNCE_TOPIC
    headers = [("traceparent", b"\xff")]
    if not rhsm_only:
        headers.append(("service", service.encode("utf-8")))
    _poll_records(consumer, _kafka_record(topic, value, headers=headers))
    calls = MagicMock()
    calls.attach_mock(handle, "handle")
    calls.attach_mock(producer.flush, "flush")
    calls.attach_mock(consumer.commit, "commit")

    app.main()

    assert [entry[0] for entry in calls.mock_calls] == [
        "handle",
        "flush",
        "commit",
        "flush",
    ]
    assert tracer.start_as_current_span.call_args_list[0].kwargs["context"] is None


@pytest.mark.parametrize(
    ("service", "redis_method", "error_type"),
    [
        ("qpc", "get", RedisConnectionError),
        ("qpc", "set", ReadOnlyError),
        ("rhsm", "set", RedisTimeoutError),
        ("rhsm", "set", ReadOnlyError),
    ],
)
def test_redis_error_runs_handler_before_committing(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
    service: str,
    redis_method: str,
    error_type: type[RedisError],
) -> None:
    consumer, producer, redis = kafka_clients
    monkeypatch.setattr(app.config, "RHSM_ONLY", service == "rhsm")
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", [service])
    error = error_type("Redis unavailable")
    getattr(redis, redis_method).side_effect = error
    handle = MagicMock()
    monkeypatch.setattr(_REGISTRY[service], "handle", handle)

    if service == "rhsm":
        topic = app.config.RHSM_TOPIC
        record = _kafka_record(topic, b'{"platform_metadata": {"request_id": "req-1"}}')
    else:
        topic = app.config.ANNOUNCE_TOPIC
        record = _kafka_record(
            topic, b'{"request_id": "req-1"}', headers=[("service", b"qpc")]
        )
    _poll_records(consumer, record)
    calls = MagicMock()
    calls.attach_mock(handle, "handle")
    calls.attach_mock(producer.flush, "flush")
    calls.attach_mock(consumer.commit, "commit")

    with caplog.at_level("WARNING", logger=app.logger.name):
        app.main()

    assert [entry[0] for entry in calls.mock_calls] == [
        "handle",
        "flush",
        "commit",
        "flush",
    ]
    warning_message = (
        "Redis retry check failed; continuing without retry tracking "
        f"[request_id=req-1 topic={topic} partition=3 offset=12]"
    )
    warning = next(log for log in caplog.records if log.getMessage() == warning_message)
    assert warning.exc_info is not None
    assert warning.exc_info[1] is error


def test_redis_retry_limit_still_skips_handler(
    monkeypatch: pytest.MonkeyPatch,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
) -> None:
    consumer, _, redis = kafka_clients
    monkeypatch.setattr(app.config, "RHSM_ONLY", False)
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", ["qpc"])
    redis.get.return_value = b"3"
    handle = MagicMock()
    monkeypatch.setattr(_REGISTRY["qpc"], "handle", handle)
    record = _kafka_record(
        app.config.ANNOUNCE_TOPIC,
        b'{"request_id": "req-1"}',
        headers=[("service", b"qpc")],
    )
    _poll_records(consumer, record)

    app.main()

    redis.get.assert_called_once_with("req-1")
    handle.assert_not_called()
    consumer.commit.assert_called_once_with()


@pytest.mark.parametrize("disable_redis", [False, True])
@pytest.mark.parametrize(
    "value",
    [
        b"{",
        b"[]",
        None,
        b"{}",
        b'{"platform_metadata": {"request_id": 10}}',
        b'{"platform_metadata": {"request_id": " "}}',
    ],
)
def test_malformed_rhsm_record_is_logged_before_commit(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kafka_clients: tuple[MagicMock, MagicMock, MagicMock],
    disable_redis: bool,
    value: bytes | None,
) -> None:
    consumer, producer, redis = kafka_clients
    monkeypatch.setattr(app.config, "RHSM_ONLY", True)
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", ["rhsm"])
    monkeypatch.setattr(app.config, "DISABLE_REDIS", disable_redis)
    handle = MagicMock()
    monkeypatch.setattr(_REGISTRY["rhsm"], "handle", handle)
    topic = app.config.RHSM_TOPIC
    valid_value = b'{"platform_metadata": {"request_id": "valid-req"}}'
    _poll_records(
        consumer,
        _kafka_record(topic, value, offset=12),
        _kafka_record(topic, valid_value, offset=13),
    )
    logs_at_commit: list[list[str]] = []
    flush_counts_at_commit: list[int] = []

    def commit() -> None:
        logs_at_commit.append(caplog.messages)
        flush_counts_at_commit.append(producer.flush.call_count)

    consumer.commit.side_effect = commit

    app.main()

    assert flush_counts_at_commit == [1, 2]
    replay_location = f"topic={topic} partition=3 offset=12"
    assert any(replay_location in message for message in logs_at_commit[0])
    handle.assert_called_once()
    assert handle.call_args.args[0] == json.loads(valid_value)
    if disable_redis:
        redis.get.assert_not_called()
    else:
        redis.get.assert_called_once_with("valid-req")
