import json
import os
from datetime import datetime
from unittest.mock import MagicMock, call, patch

import pytest
from confluent_kafka import KafkaError, KafkaException, TopicPartition
from freezegun import freeze_time

from src.puptoo import app, telemetry
from src.puptoo.exceptions import (
    FailExtractException,
    FailUploadException,
    RetryExhaustedException,
)
from src.puptoo.handlers.base import BaseHandler, FactsHandler, _get_staletime
from src.puptoo.handlers.qpc import QPCHandler
from src.puptoo.utils.puptoo_logging import ContextualFilter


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


def _setup_consumer(mock_consume: MagicMock, *messages: MagicMock) -> MagicMock:
    """Deliver the given messages and then stop the consumer loop."""
    mock_consumer = MagicMock()
    mock_consume.init_consumer.return_value = mock_consumer
    pending = iter(messages)

    def poll(timeout: float) -> MagicMock | None:
        msg = next(pending, None)
        if msg is None:
            app.running = False
        return msg

    mock_consumer.poll.side_effect = poll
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
    mock_consume = MagicMock()
    monkeypatch.setattr(app, "consume", mock_consume)
    msg = MagicMock()
    msg.error.return_value = None
    msg.topic.return_value = "resolved.announce"
    msg.headers.return_value = [("service", b"advisor")]
    msg.value.return_value = b'{"metadata": {}, "org_id": "org", "request_id": "req", "b64_identity": "e30="}'
    consumer = _setup_consumer(mock_consume, msg)
    monkeypatch.setattr(app, "running", True)
    try:
        app.main()
        span = next(
            s
            for s in exporter.get_finished_spans()
            if s.name == "puptoo.handle_message"
        )
        failed = scenario in ("extraction", "validation")
        assert span.attributes["messaging.destination.name"] == "resolved.announce"
        assert span.status.status_code == (
            StatusCode.ERROR if failed else StatusCode.UNSET
        )
        assert any(e.name == "exception" for e in span.events) == failed
        topics = [call.args[0] for call in app.send_message.call_args_list]
        assert ("inventory" in topics) == (not failed)
        consumer.commit.assert_called_once_with(message=msg, asynchronous=True)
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
    mock_config.DISABLE_REDIS = True
    mock_config.DISABLE_PROMETHEUS = True
    mock_config.KAFKA_AUTO_COMMIT = False

    # QPC message arriving at the advisor pod — header says "qpc"
    mock_msg = MagicMock()
    mock_msg.error.return_value = None
    mock_msg.headers.return_value = [("service", b"qpc")]

    counter_series = MagicMock()
    mock_metrics.kafka_consume_msg_count.labels.return_value = counter_series

    _setup_consumer(mock_consume, mock_msg)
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

    _setup_consumer(mock_consume, mock_msg)
    app.running = True
    with pytest.raises(SystemExit):
        app.main()

    mock_metrics.kafka_consume_msg_failure_count.labels.assert_called_once_with(
        "insights-puptoo"
    )
    failure_series.inc.assert_called_once()
    mock_metrics.kafka_consume_msg_count.labels.assert_not_called()


@pytest.fixture
def app_mocks(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    mocks: dict[str, MagicMock] = {}
    for name in (
        "consume",
        "init_otel",
        "instrument_outbound_http",
        "write_kafka_cert",
        "init_producer",
        "produce_mod",
        "redis_client",
        "handle_retries",
        "metrics",
        "tracer",
    ):
        mocks[name] = MagicMock()
        monkeypatch.setattr(app, name, mocks[name])
    monkeypatch.setattr(
        app,
        "instrument_kafka_producer",
        MagicMock(return_value=mocks["init_producer"].return_value),
    )
    monkeypatch.setattr(app, "running", True)
    monkeypatch.setattr(app.config, "DISABLE_PROMETHEUS", True)
    monkeypatch.setattr(app.config, "DISABLE_REDIS", False)
    monkeypatch.setattr(app.config, "KAFKA_AUTO_COMMIT", False)
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", ["rhsm"])
    monkeypatch.setattr(app.config, "ANNOUNCE_TOPIC", "resolved.announce")
    monkeypatch.setattr(app.config, "RHSM_TOPIC", "resolved.rhsm")
    return mocks


def _kafka_message(
    topic: str,
    value: bytes | None,
    *,
    offset: int,
    headers: list[tuple[str, bytes]] | None = None,
) -> MagicMock:
    msg = MagicMock()
    msg.error.return_value = None
    msg.topic.return_value = topic
    msg.partition.return_value = 2
    msg.offset.return_value = offset
    msg.value.return_value = value
    msg.headers.return_value = headers
    return msg


@pytest.fixture
def rhsm_handler(app_mocks: dict[str, MagicMock]) -> BaseHandler:
    handler = app.get_handler("rhsm")
    assert handler is not None
    return handler


@pytest.fixture
def rhsm_record() -> dict[str, object]:
    return {
        "org_id": "123",
        "platform_metadata": {"request_id": "rhsm-request"},
        "trigger": "heartbeat",
        "consumer": {"facts": {"network.fqdn": "host.example.com"}},
    }


@pytest.mark.parametrize("processing_enabled", [True, False])
@pytest.mark.parametrize("trace_header", [None, "traceparent", "tracestate"])
def test_rhsm_topic_reaches_handler_without_service_header(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_mocks: dict[str, MagicMock],
    rhsm_handler: BaseHandler,
    rhsm_record: dict[str, object],
    processing_enabled: bool,
    trace_header: str | None,
) -> None:
    monkeypatch.setenv("RHSM_PROCESSING_ENABLED", str(processing_enabled))
    monkeypatch.setenv("RHSM_PUBLISH_ENABLED", "true")
    monkeypatch.setattr(app.config, "KAFKA_AUTO_COMMIT", True)
    monkeypatch.setattr(telemetry, "OTEL_ENABLED", True)
    monkeypatch.setattr(telemetry, "OTEL_MQ_ENABLED", True)
    handle = MagicMock(wraps=rhsm_handler.handle)
    monkeypatch.setattr(type(rhsm_handler), "handle", handle)
    headers = [(trace_header, b"\xff")] if trace_header else None
    msg = _kafka_message(
        "resolved.rhsm", json.dumps(rhsm_record).encode(), offset=10, headers=headers
    )
    consumer = _setup_consumer(app_mocks["consume"], msg)
    consumer.commit.return_value = []
    calls = MagicMock()
    calls.attach_mock(handle, "handle")
    calls.attach_mock(consumer.commit, "commit")

    with caplog.at_level("DEBUG", logger=type(rhsm_handler).__module__):
        app.main()

    app_mocks["consume"].init_consumer.assert_called_once_with(
        app.config.RHSM_TOPIC, auto_commit=False
    )
    consume_count = app_mocks["metrics"].kafka_consume_msg_count.labels
    consume_count.assert_called_once_with(app.config.APP_NAME)
    consume_count.return_value.inc.assert_called_once_with()
    handle.assert_called_once_with(
        rhsm_record,
        "rhsm",
        {
            "account": "unknown",
            "org_id": "123",
            "request_id": "rhsm-request",
            "trigger": "heartbeat",
            "service": "rhsm",
            "topic": "resolved.rhsm",
            "partition": 2,
            "offset": 10,
        },
        send_message=None,
    )
    assert ("Received RHSM record" in caplog.text) is processing_enabled
    assert ("RHSM processing disabled" in caplog.text) is not processing_enabled
    span = app_mocks["tracer"].start_as_current_span
    span_attributes = span.call_args.kwargs["attributes"]
    assert span_attributes["messaging.destination.name"] == "resolved.rhsm"
    app_mocks["redis_client"].assert_not_called()
    app_mocks["handle_retries"].assert_not_called()
    app_mocks["init_producer"].assert_not_called()
    consumer.commit.assert_called_once_with(message=msg, asynchronous=False)
    assert [entry[0] for entry in calls.mock_calls] == ["handle", "commit"]
    consumer.close.assert_called_once_with()


@pytest.mark.parametrize("enabled_handlers", [None, ["qpc", "advisor"]])
@pytest.mark.parametrize("announce_error", [None, RuntimeError("handler failed")])
def test_announce_consumer_routes_by_service_header(
    monkeypatch: pytest.MonkeyPatch,
    app_mocks: dict[str, MagicMock],
    rhsm_handler: BaseHandler,
    enabled_handlers: list[str] | None,
    announce_error: RuntimeError | None,
) -> None:
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", enabled_handlers)
    rhsm_handle = MagicMock()
    qpc_handle = MagicMock(side_effect=announce_error)
    monkeypatch.setattr(type(rhsm_handler), "handle", rhsm_handle)
    monkeypatch.setattr(QPCHandler, "handle", qpc_handle)
    payload = {"account": "legacy-account", "org_id": "123", "request_id": "announce"}
    announce = _kafka_message(
        app.config.ANNOUNCE_TOPIC,
        json.dumps(payload).encode(),
        offset=10,
        headers=[("service", b"qpc")],
    )
    rhsm_header = _kafka_message(
        app.config.ANNOUNCE_TOPIC, b"{}", offset=11, headers=[("service", b"rhsm")]
    )
    consumer = _setup_consumer(app_mocks["consume"], announce, rhsm_header)
    calls = MagicMock()
    calls.attach_mock(app_mocks["init_producer"].return_value.flush, "flush")
    calls.attach_mock(consumer.commit, "commit")
    calls.attach_mock(qpc_handle, "handle_announce")

    app.main()

    app_mocks["consume"].init_consumer.assert_called_once_with(
        app.config.ANNOUNCE_TOPIC, auto_commit=False
    )
    rhsm_handle.assert_not_called()
    app_mocks["handle_retries"].assert_called_once_with(
        app_mocks["redis_client"].return_value, "announce"
    )
    consume_count = app_mocks["metrics"].kafka_consume_msg_count.labels
    assert consume_count.call_args_list == [call(app.config.APP_NAME)] * 2
    assert consume_count.return_value.inc.call_count == 2
    assert calls.mock_calls == [
        call.handle_announce(
            payload,
            "qpc",
            {**payload, "service": "qpc"},
            send_message=app.send_message,
        ),
        call.flush(),
        call.commit(message=announce, asynchronous=True),
        call.flush(),
        call.commit(message=rhsm_header, asynchronous=True),
        call.flush(),  # Shutdown.
    ]


@pytest.mark.parametrize(
    "enabled_handlers, rhsm_topic, error",
    [
        (["qpc", "rhsm"], "resolved.rhsm", "ENABLED_HANDLERS=rhsm cannot be combined"),
        (
            ["rhsm", "advisor"],
            "resolved.rhsm",
            "ENABLED_HANDLERS=rhsm cannot be combined",
        ),
        (["rhsm"], "resolved.announce", "RHSM_TOPIC and ANNOUNCE_TOPIC must differ"),
        (["rhsm"], "^resolved.*", "RHSM_TOPIC must name a single Kafka topic"),
        (["rhsm"], "", "RHSM_TOPIC must name a single Kafka topic"),
        (["rhsm"], "   ", "RHSM_TOPIC must name a single Kafka topic"),
        (["rhsm"], "resolved.rhsm ", "RHSM_TOPIC must name a single Kafka topic"),
    ],
    ids=[
        "mixed-last",
        "mixed-first",
        "equal-topics",
        "pattern-topic",
        "empty-topic",
        "blank-topic",
        "padded-topic",
    ],
)
def test_invalid_rhsm_configuration_exits_before_kafka_startup(
    monkeypatch: pytest.MonkeyPatch,
    app_mocks: dict[str, MagicMock],
    enabled_handlers: list[str],
    rhsm_topic: str,
    error: str,
) -> None:
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", enabled_handlers)
    monkeypatch.setattr(app.config, "RHSM_TOPIC", rhsm_topic)

    with pytest.raises(SystemExit, match=error):
        app.main()

    app_mocks["consume"].init_consumer.assert_not_called()
    app_mocks["init_producer"].assert_not_called()
    app_mocks["redis_client"].assert_not_called()


@pytest.mark.parametrize("auto_commit", [False, True])
@pytest.mark.parametrize("bad_header", [False, True])
def test_announce_only_consumer_respects_auto_commit(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_mocks: dict[str, MagicMock],
    auto_commit: bool,
    bad_header: bool,
) -> None:
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", ["qpc"])
    monkeypatch.setattr(app.config, "KAFKA_AUTO_COMMIT", auto_commit)
    headers = [("service", b"\xff")] if bad_header else None
    msg = _kafka_message(app.config.ANNOUNCE_TOPIC, b"{}", offset=10, headers=headers)
    consumer = _setup_consumer(app_mocks["consume"], msg)
    consumer.commit.return_value = None  # The asynchronous API returns no result.
    calls = MagicMock()
    calls.attach_mock(app_mocks["init_producer"].return_value.flush, "flush")
    calls.attach_mock(consumer.commit, "commit")

    app.main()

    app_mocks["consume"].init_consumer.assert_called_once_with(
        app.config.ANNOUNCE_TOPIC, auto_commit=auto_commit
    )
    consume_count = app_mocks["metrics"].kafka_consume_msg_count.labels
    consume_count.assert_called_once_with(app.config.APP_NAME)
    consume_count.return_value.inc.assert_called_once_with()
    assert (
        "An error occurred during message processing" in caplog.messages
    ) is bad_header
    expected = [call.flush()]
    if bad_header or not auto_commit:
        expected.append(call.commit(message=msg, asynchronous=True))
    assert calls.mock_calls == [*expected, call.flush()]  # Include shutdown flush.


@pytest.mark.parametrize(
    "bad_value, logged_fields",
    [
        (b"not-json", {}),
        (b"\xff", {}),
        (None, {}),
        (b"[]", {}),
        (b"{}", {}),
        (
            b'{"org_id": "123", "trigger": "heartbeat"}',
            {"org_id": "123", "trigger": "heartbeat"},
        ),
        (
            b'{"org_id": "123", "trigger": "heartbeat", "platform_metadata": []}',
            {"org_id": "123", "trigger": "heartbeat"},
        ),
        (
            b'{"org_id": "123", "trigger": "heartbeat", "platform_metadata": {}}',
            {"org_id": "123", "trigger": "heartbeat"},
        ),
        (
            b'{"org_id": 123, "trigger": "heartbeat", "platform_metadata": {"request_id": "req"}}',
            {"request_id": "req", "trigger": "heartbeat"},
        ),
        (
            b'{"org_id": "123", "trigger": "heartbeat", "platform_metadata": {"request_id": 123}}',
            {"org_id": "123", "trigger": "heartbeat"},
        ),
        (
            b'{"org_id": "123", "trigger": false, "platform_metadata": {"request_id": "req"}}',
            {"org_id": "123", "request_id": "req"},
        ),
        (
            b'{"org_id": "123", "trigger": "heartbeat", "platform_metadata": {"request_id": " "}}',
            {"org_id": "123", "trigger": "heartbeat"},
        ),
    ],
)
def test_rhsm_malformed_record_is_logged_and_committed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_mocks: dict[str, MagicMock],
    rhsm_handler: BaseHandler,
    bad_value: bytes | None,
    logged_fields: dict[str, str],
) -> None:
    monkeypatch.delenv("RHSM_PROCESSING_ENABLED", raising=False)
    handle = MagicMock(wraps=rhsm_handler.handle)
    monkeypatch.setattr(type(rhsm_handler), "handle", handle)
    valid_envelope: dict[str, object] = {
        "org_id": "123",
        "platform_metadata": {"request_id": "rhsm-request"},
        "trigger": "future-trigger",
    }
    bad = _kafka_message("resolved.rhsm", bad_value, offset=10)
    good = _kafka_message(
        "resolved.rhsm", json.dumps(valid_envelope).encode(), offset=11
    )
    consumer = _setup_consumer(app_mocks["consume"], bad, good)
    log_context = {
        "org_id": "unknown",
        "request_id": "unknown",
        "trigger": "unknown",
        **logged_fields,
    }
    failure_log = (
        "Failed to process RHSM record [topic=resolved.rhsm partition=2 offset=10 "
        "org_id={org_id} request_id={request_id} trigger={trigger}]"
    ).format(**log_context)

    def commit(*, message: MagicMock, asynchronous: bool) -> list[TopicPartition]:
        if message is bad:
            assert failure_log in caplog.messages
        return []

    consumer.commit.side_effect = commit
    with caplog.at_level("INFO"):
        app.main()

    handle.assert_called_once()
    assert handle.call_args.args[0] == valid_envelope
    assert consumer.commit.call_args_list == [
        call(message=bad, asynchronous=False),
        call(message=good, asynchronous=False),
    ]
    app_mocks["handle_retries"].assert_not_called()


def test_rhsm_handler_and_commit_failures_log_the_record(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_mocks: dict[str, MagicMock],
    rhsm_handler: BaseHandler,
    rhsm_record: dict[str, object],
) -> None:
    handle = MagicMock(side_effect=[RuntimeError("handler failed"), None])
    monkeypatch.setattr(type(rhsm_handler), "handle", handle)
    value = json.dumps(rhsm_record).encode()
    first = _kafka_message("resolved.rhsm", value, offset=10)
    second = _kafka_message("resolved.rhsm", value, offset=11)
    consumer = _setup_consumer(app_mocks["consume"], first, second)
    error = KafkaError(KafkaError.NOT_COORDINATOR)
    consumer.commit.side_effect = [
        KafkaException(error),
        [MagicMock(error=error)],
    ]

    app.main()

    assert (
        "Failed to process RHSM record [topic=resolved.rhsm partition=2 offset=10 "
        "org_id=123 request_id=rhsm-request trigger=heartbeat]" in caplog.text
    )
    assert (
        "Failed to commit Kafka record [topic=resolved.rhsm partition=2 offset=10 "
        "org_id=123 request_id=rhsm-request trigger=heartbeat]" in caplog.text
    )
    assert (
        "Failed to commit Kafka record [topic=resolved.rhsm partition=2 offset=11 "
        "org_id=123 request_id=rhsm-request trigger=heartbeat]" in caplog.text
    )
    assert handle.call_count == 2
    assert consumer.commit.call_args_list == [
        call(message=first, asynchronous=False),
        call(message=second, asynchronous=False),
    ]


def test_interrupted_rhsm_handler_does_not_commit(
    monkeypatch: pytest.MonkeyPatch,
    app_mocks: dict[str, MagicMock],
    rhsm_handler: BaseHandler,
    rhsm_record: dict[str, object],
) -> None:
    handle = MagicMock(side_effect=SystemExit)
    monkeypatch.setattr(type(rhsm_handler), "handle", handle)
    msg = _kafka_message("resolved.rhsm", json.dumps(rhsm_record).encode(), offset=10)
    consumer = _setup_consumer(app_mocks["consume"], msg)

    with pytest.raises(SystemExit):
        app.main()

    handle.assert_called_once()
    consumer.commit.assert_not_called()


@pytest.mark.parametrize(
    "enabled_handlers, topic, partition, offset, error_code",
    [
        (["rhsm"], "resolved.rhsm", 2, 10, KafkaError._BAD_COMPRESSION),
        (["qpc"], "resolved.announce", 3, 11, KafkaError._BAD_COMPRESSION),
        (None, None, None, None, KafkaError._ALL_BROKERS_DOWN),
    ],
    ids=["rhsm", "announce", "broker"],
)
def test_poll_error_logs_coordinates_without_committing(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    app_mocks: dict[str, MagicMock],
    enabled_handlers: list[str] | None,
    topic: str | None,
    partition: int | None,
    offset: int | None,
    error_code: int,
) -> None:
    monkeypatch.setattr(app.config, "ENABLED_HANDLERS", enabled_handlers)
    mock_exit = MagicMock(side_effect=SystemExit)
    monkeypatch.setattr(
        app, "os", MagicMock(_exit=mock_exit, EX_SOFTWARE=os.EX_SOFTWARE)
    )
    monkeypatch.setattr(app.threadctx, "request_id", "previous-request", raising=False)
    monkeypatch.setattr(app.threadctx, "org_id", "previous-org", raising=False)
    error = KafkaError(error_code)
    msg = MagicMock()
    msg.topic.return_value = topic
    msg.partition.return_value = partition
    msg.offset.return_value = offset
    msg.error.return_value = error
    consumer = _setup_consumer(app_mocks["consume"], msg)

    context_filter = ContextualFilter()
    caplog.handler.addFilter(context_filter)
    try:
        with pytest.raises(SystemExit):
            app.main()
    finally:
        caplog.handler.removeFilter(context_filter)

    mock_exit.assert_called_once_with(os.EX_SOFTWARE)
    (record,) = [
        record
        for record in caplog.records
        if record.getMessage().startswith("Consumer error:")
    ]
    assert record.getMessage() == (
        f"Consumer error: {error} [topic={topic} partition={partition} offset={offset}]"
    )
    assert tuple(vars(record)[field] for field in ("topic", "partition", "offset")) == (
        topic,
        partition,
        offset,
    )
    assert vars(record)["request_id"] == vars(record)["org_id"] == "unknown"
    consumer.commit.assert_not_called()
