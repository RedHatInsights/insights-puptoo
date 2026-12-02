from confluent_kafka import Consumer

from ..utils import config
from .auth import kafka_auth_config


def init_consumer(topic: str, *, auto_commit: bool) -> Consumer:
    connection_info = {
        "group.id": config.GROUP_ID,
        "queued.max.messages.kbytes": config.KAFKA_QUEUE_MAX_KBYTES,
        "enable.auto.commit": auto_commit,
        "allow.auto.create.topics": config.KAFKA_ALLOW_CREATE_TOPICS,
        "max.poll.interval.ms": config.KAFKA_CONSUMER_MAXPOLL_INTERVAL,
        "bootstrap.servers": ",".join(config.BOOTSTRAP_SERVERS),
    }

    kafka_auth_config(connection_info)

    consumer = Consumer(connection_info)
    consumer.subscribe([topic])
    return consumer
