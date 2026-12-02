from unittest.mock import patch

import pytest

from src.puptoo.mq import consume


@pytest.mark.parametrize(
    "topic, auto_commit", [("resolved.announce", True), ("resolved.rhsm", False)]
)
def test_consumer_subscribes_to_one_topic(topic: str, auto_commit: bool) -> None:
    with (
        patch.object(consume, "Consumer") as consumer_class,
        patch.object(consume, "kafka_auth_config"),
    ):
        consumer = consume.init_consumer(topic, auto_commit=auto_commit)
    assert consumer_class.call_args.args[0]["enable.auto.commit"] is auto_commit
    consumer_class.return_value.subscribe.assert_called_once_with([topic])
    assert consumer is consumer_class.return_value
