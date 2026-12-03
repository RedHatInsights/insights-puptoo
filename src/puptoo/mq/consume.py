from confluent_kafka import Consumer

from ..utils import config
from .auth import kafka_auth_config


def init_consumer() -> Consumer:

    connection_info = {
        "group.id": config.GROUP_ID,
        "queued.max.messages.kbytes": config.KAFKA_QUEUE_MAX_KBYTES,
        "enable.auto.commit": config.KAFKA_AUTO_COMMIT,
        "allow.auto.create.topics": config.KAFKA_ALLOW_CREATE_TOPICS,
        "max.poll.interval.ms": config.KAFKA_CONSUMER_MAXPOLL_INTERVAL,
        "bootstrap.servers": ",".join(config.BOOTSTRAP_SERVERS),
    }

    kafka_auth_config(connection_info)

    consumer = Consumer(connection_info)

    topic = config.RHSM_TOPIC if config.RHSM_ONLY else config.ANNOUNCE_TOPIC
    consumer.subscribe([topic])
    return consumer
