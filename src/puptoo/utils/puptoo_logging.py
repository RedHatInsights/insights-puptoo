import os
import sys
import logging
import socket
from threading import local
from logstash_formatter import LogstashFormatterV1

from . import config


threadctx = local()
NO_REQUEST_CONTEXT = {"request_id": None, "account": None, "org_id": None}


def clowder_config():
    # Cloudwatch Configuration with Clowder
    if os.environ.get("ACG_CONFIG"):
        import app_common_python

        cfg = app_common_python.LoadedConfig
        if cfg.logging:
            cw = cfg.logging.cloudwatch
            return cw.accessKeyId, cw.secretAccessKey, cw.region, cw.logGroup, False
        else:
            return None, None, None, None, None


def non_clowder_config():
    aws_access_key_id = os.getenv("AWS_ACCESS_KEY_ID", None)
    aws_secret_access_key = os.getenv("AWS_SECRET_ACCESS_KEY", None)
    aws_region_name = os.getenv("AWS_REGION_NAME", None)
    aws_log_group = os.getenv("AWS_LOG_GROUP", "platform")
    create_log_group = str(os.getenv("AWS_CREATE_LOG_GROUP")).lower() == "true"
    return (
        aws_access_key_id,
        aws_secret_access_key,
        aws_region_name,
        aws_log_group,
        create_log_group,
    )


def initialize_logging():
    if any("KUBERNETES" in k for k in os.environ):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(LogstashFormatterV1())
        handler.addFilter(ContextualFilter())
        logging.root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
        logging.root.addHandler(handler)
    else:
        logging.basicConfig(
            level=config.LOG_LEVEL,
            format="%(threadName)s %(levelname)s %(name)s - %(message)s",
        )

    if os.environ.get("ACG_CONFIG"):
        f = clowder_config
    else:
        f = non_clowder_config

    (
        aws_access_key_id,
        aws_secret_access_key,
        aws_region_name,
        aws_log_group,
        create_log_group,
    ) = f()

    if all((aws_access_key_id, aws_secret_access_key, aws_region_name, aws_log_group)):
        from boto3.session import Session
        import watchtower

        boto3_session = Session(
            aws_access_key_id=aws_access_key_id,
            aws_secret_access_key=aws_secret_access_key,
            region_name=aws_region_name,
        )
        boto3_client = boto3_session.client("logs")

        # configure logging to use watchtower
        cw_handler = watchtower.CloudWatchLogHandler(
            boto3_client=boto3_client,
            log_group_name=aws_log_group,
            log_stream_name=socket.gethostname(),
            create_log_group=create_log_group,
        )

        cw_handler.setFormatter(LogstashFormatterV1())
        cw_handler.addFilter(ContextualFilter())
        logging.root.addHandler(cw_handler)

    logger = logging.getLogger(config.APP_NAME)

    return logger


def _get_trace_context():
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        ctx = span.get_span_context()
        if ctx and ctx.trace_id:
            return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
    except Exception:
        pass
    return "", ""


class ContextualFilter(logging.Filter):
    """
    This filter gets the request_id from the message and adds it to
    each log record. This way we do not have to explicitly retreive/pass
    around the request_id for each log message
    """

    def filter(self, log_record: logging.LogRecord) -> bool:
        # Explicit context, including None for group-wide logs, takes precedence.
        log_record.__dict__.setdefault(
            "request_id", getattr(threadctx, "request_id", "-1")
        )
        log_record.__dict__.setdefault(
            "account", getattr(threadctx, "account", "000001")
        )
        log_record.__dict__.setdefault("org_id", getattr(threadctx, "org_id", "000001"))

        log_record.trace_id, log_record.span_id = _get_trace_context()

        return True
