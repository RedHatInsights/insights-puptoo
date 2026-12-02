import os
import logging

APP_NAME = os.getenv("APP_NAME", "insights-puptoo")

logger = logging.getLogger(APP_NAME)

CLOWDER_ENABLED = os.getenv("CLOWDER_ENABLED", "").lower() in ("true", "t", "yes", "y")


#  RHINENG-30160: names carrying any of these tokens hold a credential and must
#  never be logged verbatim, regardless of which subsystem they belong to.
_SENSITIVE_NAME_TOKENS = ("PASSWORD", "SECRET", "TOKEN", "KEY")


def log_config():
    import sys

    for k, v in sys.modules[__name__].__dict__.items():
        if k == k.upper():
            if k == "KAFKA_BROKER":
                continue
            if any(token in k.split("_") for token in _SENSITIVE_NAME_TOKENS):
                continue
            logger.info("Using %s: %s", k, v)

    if CLOWDER_ENABLED:
        logger.info(
            "Using CLOWDAPP KAFKA_BROKER: %s:%s",
            LoadedConfig.kafka.brokers[0].hostname,
            LoadedConfig.kafka.brokers[0].port,
        )


def get_namespace():
    try:
        with open("/var/run/secrets/kubernetes.io/serviceaccount/namespace", "r") as f:
            namespace = f.read()
        return namespace
    except EnvironmentError:
        logger.info("Not running in openshift")


_rhsm_topic_name: str = "platform.upload-processor.rhsm-host-records"
RHSM_TOPIC: str

# Shim layer for dual support of using Clowder and Legacy Mode
if CLOWDER_ENABLED:
    logger.info("Using Clowder Operator...")
    from app_common_python import LoadedConfig, KafkaTopics, KafkaServers
    from app_common_python.types import TopicConfig

    BOOTSTRAP_SERVERS = KafkaServers
    KAFKA_BROKER = LoadedConfig.kafka.brokers[0]
    ANNOUNCE_TOPIC = os.getenv(
        "ANNOUNCE_TOPIC", KafkaTopics["platform.upload.announce"].name
    )
    # Existing Clowder configurations may not declare the RHSM topic yet.
    _rhsm_topic: TopicConfig | None = KafkaTopics.get(_rhsm_topic_name)
    _clowder_rhsm_topic_name: object = _rhsm_topic.name if _rhsm_topic else None
    RHSM_TOPIC = os.getenv("RHSM_TOPIC") or (
        _clowder_rhsm_topic_name
        if isinstance(_clowder_rhsm_topic_name, str) and _clowder_rhsm_topic_name
        else _rhsm_topic_name
    )
    INVENTORY_TOPIC = (
        os.getenv("INVENTORY_TOPIC")
        or KafkaTopics["platform.inventory.host-ingress-p1"].name
    )
    VALIDATION_TOPIC = os.getenv(
        "VALIDATION_TOPIC", KafkaTopics["platform.upload.validation"].name
    )
    TRACKER_TOPIC = os.getenv(
        "TRACKER_TOPIC", KafkaTopics["platform.payload-status"].name
    )
    PROMETHEUS_PORT = int(os.getenv("PROMETHEUS_PORT", LoadedConfig.metricsPort))
    LOG_GROUP = os.getenv("LOG_GROUP", LoadedConfig.logging.cloudwatch.logGroup)

    # Storage secrets
    BUCKET_NAME = os.getenv(
        "PUPTOO_BUCKET", LoadedConfig.objectStore.buckets[0].requestedName
    )
    S3_ENDPOINT = os.getenv(
        "S3_ENDPOINT",
        f"{LoadedConfig.objectStore.hostname}:{LoadedConfig.objectStore.port}",
    )
    AWS_ACCESS_KEY = os.getenv(
        "STORAGE_ACCESS_KEY", LoadedConfig.objectStore.buckets[0].accessKey
    )
    AWS_SECRET_KEY = os.getenv(
        "STORAGE_SECRET_KEY", LoadedConfig.objectStore.buckets[0].secretKey
    )
    _use_ssl_default = LoadedConfig.objectStore.tls
    _use_ssl_env = os.getenv("USE_SSL")
    USE_SSL = (
        _use_ssl_env.lower() in ("true", "t", "yes", "y")
        if _use_ssl_env is not None
        else _use_ssl_default
    )
    REDIS_HOST = LoadedConfig.inMemoryDb.hostname
    REDIS_PORT = LoadedConfig.inMemoryDb.port
    try:
        REDIS_PASSWORD = LoadedConfig.inMemoryDb.password
    except AttributeError:
        REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", None)

else:
    KAFKA_BROKER = None
    BOOTSTRAP_SERVERS = os.getenv("BOOTSTRAP_SERVERS", "kafka:29092").split(",")
    ANNOUNCE_TOPIC = os.getenv("ANNOUNCE_TOPIC", "platform.upload.announce")
    RHSM_TOPIC = os.getenv("RHSM_TOPIC", _rhsm_topic_name)
    INVENTORY_TOPIC = os.getenv("INVENTORY_TOPIC", "platform.inventory.host-ingress")
    VALIDATION_TOPIC = os.getenv("VALIDATION_TOPIC", "platform.upload.validation")
    TRACKER_TOPIC = os.getenv("TRACKER_TOPIC", "platform.payload-status")
    PROMETHEUS_PORT = int(os.getenv("PROMETHEUS_PORT", 8000))
    LOG_GROUP = os.getenv("LOG_GROUP", "platform-dev")

    # Storage secrets
    BUCKET_NAME = os.getenv("PUPTOO_BUCKET", "insights-upload-puptoo")
    S3_ENDPOINT = os.getenv("S3_ENDPOINT", "minio:9000")
    AWS_ACCESS_KEY = os.getenv(
        "STORAGE_ACCESS_KEY", os.getenv("MINIO_ACCESS_KEY", None)
    )
    AWS_SECRET_KEY = os.getenv(
        "STORAGE_SECRET_KEY", os.getenv("MINIO_SECRET_KEY", None)
    )
    USE_SSL = os.getenv("USE_SSL", "").lower() in ("true", "t", "yes", "y")
    REDIS_HOST = os.getenv("REDIS_HOST", "redis")
    REDIS_PORT = os.getenv("REDIS_PORT", 6379)
    REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", None)

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
GROUP_ID = os.getenv("GROUP_ID", APP_NAME)
FACT_EXTRACT_LOGLEVEL = os.getenv("FACT_EXTRACT_LOGLEVEL", "ERROR")
DISABLE_PROMETHEUS = os.getenv("DISABLE_PROMETHEUS", "").lower() in (
    "true",
    "t",
    "yes",
    "y",
)
MAX_EXTRACTED_SIZE = os.getenv("MAX_EXTRACTED_SIZE", 1000000000)  # 1GB Default
MAX_EXTRACTED_SIZE_L2 = os.getenv("MAX_EXTRACTED_SIZE_L2", 536870912)  # 512MB Default
NAMESPACE = get_namespace()
HOSTNAME = os.environ.get("HOSTNAME")
BUILD_COMMIT = os.getenv("OPENSHIFT_BUILD_COMMIT", "not_in_openshift")
KAFKA_QUEUE_MAX_KBYTES = os.getenv("KAFKA_QUEUE_MAX_KBYTES", 1024)
KAFKA_AUTO_COMMIT: bool = os.getenv("KAFKA_AUTO_COMMIT", "").lower() in (
    "true",
    "t",
    "yes",
    "y",
)
KAFKA_ALLOW_CREATE_TOPICS = os.getenv("KAFKA_ALLOW_CREATE_TOPICS", "").lower() in (
    "true",
    "t",
    "yes",
    "y",
)
KAFKA_CONSUMER_MAXPOLL_INTERVAL = int(
    os.getenv("KAFKA_CONSUMER_MAXPOLL_INTERVAL", 600000)
)
KAFKA_LOGGER = os.getenv("KAFKA_LOGGER", "ERROR").upper()
KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE = int(
    os.getenv("KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE", 2097152)
)
DISABLE_REDIS = os.getenv("DISABLE_REDIS", "").lower() in ("true", "t", "yes", "y")
REDIS_SSL = True if REDIS_PASSWORD else False
DISABLE_S3_UPLOAD = os.getenv("DISABLE_S3_UPLOAD", "").lower() in (
    "true",
    "t",
    "yes",
    "y",
)
IMAGE_TAG = os.getenv("IMAGE_TAG", "unknown")


def get_build_version():
    return os.getenv("OPENSHIFT_BUILD_COMMIT", "unknown")


# QPC config variables (RHINENG-27919 / 2.2)
MAX_HOSTS_PER_REP = int(os.getenv("MAX_HOSTS_PER_REP", 10000))
QPC_PROCESSING_ENABLED = os.getenv("QPC_PROCESSING_ENABLED", "true").lower() in (
    "true",
    "t",
    "yes",
    "y",
)
QPC_HOSTS_TRANSFORMATION_ENABLED = os.getenv(
    "QPC_HOSTS_TRANSFORMATION_ENABLED", "true"
).lower() in (
    "true",
    "t",
    "yes",
    "y",
)
DISCOVERY_HOST_TTL = os.getenv("DISCOVERY_HOST_TTL", "29")
SATELLITE_HOST_TTL = os.getenv("SATELLITE_HOST_TTL", "29")
BYPASS_PAYLOAD_EXPIRATION = os.getenv("BYPASS_PAYLOAD_EXPIRATION", "").lower() in (
    "true",
    "t",
    "yes",
    "y",
)
# Comma-separated announce handlers (e.g. "advisor,compliance"), or "rhsm" alone.
# Unset, empty, whitespace-only, or a value with no valid entries after
# stripping (e.g. ",,  ,") all fail open to None (accept all announce handlers),
# consistent with the unset case, rather than yielding an empty/malformed list.
ENABLED_HANDLERS: list[str] | None = None
_enabled_handlers_env = os.getenv("ENABLED_HANDLERS")
if _enabled_handlers_env:
    _enabled_handlers_parsed = [
        handler.strip()
        for handler in _enabled_handlers_env.split(",")
        if handler.strip()
    ]
    ENABLED_HANDLERS = _enabled_handlers_parsed or None
else:
    ENABLED_HANDLERS = None
