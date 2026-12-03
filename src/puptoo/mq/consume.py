import logging

from confluent_kafka import Consumer, KafkaError, TopicPartition

from ..utils import config
from ..utils.puptoo_logging import NO_REQUEST_CONTEXT
from .auth import kafka_auth_config

logger = logging.getLogger(config.APP_NAME)


def _on_commit(error: KafkaError | None, partitions: list[TopicPartition]) -> None:
    if error is not None and error.code() == KafkaError._NO_OFFSET:
        return

    # poll() can deliver an earlier commit result covering multiple partitions.
    # The thread-local request context may belong to an unrelated record.
    request_error = str(error) if error is not None else None
    request_error_logged = False
    for partition in partitions:
        partition_error = partition.error or error
        # The assignment can include partitions with no offset to commit.
        if partition_error is None or partition.offset < 0:
            continue
        partition_error_text = str(partition_error)
        logger.error(
            "Kafka offset commit failed [group_id=%s topic=%s partition=%s commit_offset=%s]: %s",
            config.GROUP_ID,
            partition.topic,
            partition.partition,
            partition.offset,
            partition_error_text,
            extra=NO_REQUEST_CONTEXT,
        )
        if partition_error_text == request_error:
            request_error_logged = True

    if request_error is not None and not request_error_logged:
        logger.error(
            "Kafka offset commit failed [group_id=%s]: %s",
            config.GROUP_ID,
            request_error,
            extra=NO_REQUEST_CONTEXT,
        )


def init_consumer() -> Consumer:

    connection_info = {
        "group.id": config.GROUP_ID,
        "queued.max.messages.kbytes": config.KAFKA_QUEUE_MAX_KBYTES,
        "enable.auto.commit": config.KAFKA_AUTO_COMMIT,
        "allow.auto.create.topics": config.KAFKA_ALLOW_CREATE_TOPICS,
        "max.poll.interval.ms": config.KAFKA_CONSUMER_MAXPOLL_INTERVAL,
        "bootstrap.servers": ",".join(config.BOOTSTRAP_SERVERS),
        "on_commit": _on_commit,
    }

    kafka_auth_config(connection_info)

    consumer = Consumer(connection_info)

    topic = config.RHSM_TOPIC if config.RHSM_ONLY else config.ANNOUNCE_TOPIC
    consumer.subscribe([topic])
    return consumer
