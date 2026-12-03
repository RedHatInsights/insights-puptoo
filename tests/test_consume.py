from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from confluent_kafka import KafkaError, TopicPartition

from src.puptoo.mq import consume
from src.puptoo.utils.puptoo_logging import ContextualFilter, threadctx


@pytest.fixture
def commit_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[KafkaError | None, list[TopicPartition]], None]:
    consumer_class = MagicMock()
    monkeypatch.setattr(consume, "Consumer", consumer_class)
    monkeypatch.setattr(consume.config, "GROUP_ID", "test-group")

    consume.init_consumer()
    return consumer_class.call_args.args[0]["on_commit"]


def test_commit_callback_logs_attempted_offsets(
    commit_callback: Callable[[KafkaError | None, list[TopicPartition]], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = KafkaError(KafkaError.REBALANCE_IN_PROGRESS)
    commit_callback(
        error,
        [
            TopicPartition("input-topic", 0, 13),
            TopicPartition("input-topic", 1),
            TopicPartition("input-topic", 2, 19),
        ],
    )

    assert caplog.messages == [
        f"Kafka offset commit failed [group_id=test-group topic=input-topic partition=0 commit_offset=13]: {error}",
        f"Kafka offset commit failed [group_id=test-group topic=input-topic partition=2 commit_offset=19]: {error}",
    ]


def test_commit_callback_logs_partition_error_without_request_error(
    commit_callback: Callable[[KafkaError | None, list[TopicPartition]], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = KafkaError(KafkaError.TOPIC_AUTHORIZATION_FAILED)
    failed = MagicMock(
        spec=TopicPartition, topic="input-topic", partition=2, offset=19, error=error
    )
    commit_callback(None, [TopicPartition("input-topic", 0, 13), failed])

    assert caplog.messages == [
        f"Kafka offset commit failed [group_id=test-group topic=input-topic partition=2 commit_offset=19]: {error}"
    ]


def test_commit_callback_preserves_distinct_errors_without_request_context(
    commit_callback: Callable[[KafkaError | None, list[TopicPartition]], None],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for field in ("request_id", "account", "org_id"):
        monkeypatch.setattr(threadctx, field, f"previous-{field}", raising=False)
    monkeypatch.setattr(
        caplog.handler, "filters", [*caplog.handler.filters, ContextualFilter()]
    )
    error = KafkaError(KafkaError._TIMED_OUT)
    partition_error = KafkaError(KafkaError.REBALANCE_IN_PROGRESS)
    failed = MagicMock(
        spec=TopicPartition,
        topic="input-topic",
        partition=2,
        offset=19,
        error=partition_error,
    )
    commit_callback(error, [failed])

    assert caplog.messages == [
        f"Kafka offset commit failed [group_id=test-group topic=input-topic partition=2 commit_offset=19]: {partition_error}",
        f"Kafka offset commit failed [group_id=test-group]: {error}",
    ]
    for log in caplog.records:
        assert (log.request_id, log.account, log.org_id) == (None, None, None)


def test_commit_callback_reports_failure_without_offsets(
    commit_callback: Callable[[KafkaError | None, list[TopicPartition]], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = KafkaError(KafkaError._ASSIGNMENT_LOST)
    commit_callback(error, [])

    assert caplog.messages == [
        f"Kafka offset commit failed [group_id=test-group]: {error}"
    ]


def test_commit_callback_ignores_success_and_no_offset(
    commit_callback: Callable[[KafkaError | None, list[TopicPartition]], None],
    caplog: pytest.LogCaptureFixture,
) -> None:
    commit_callback(None, [TopicPartition("input-topic", 0, 13)])
    commit_callback(
        KafkaError(KafkaError._NO_OFFSET), [TopicPartition("input-topic", 1)]
    )

    assert not caplog.messages
