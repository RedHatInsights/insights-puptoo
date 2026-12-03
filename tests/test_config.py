"""Tests for the QPC config variables added to src.puptoo.utils.config.

RHINENG-29853 (TDD, this file) / RHINENG-27919 (implementation).
"""

import importlib
from types import SimpleNamespace

import app_common_python
import pytest


def _reload_config(monkeypatch, env_overrides):
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)
    import src.puptoo.utils.config as config_mod

    importlib.reload(config_mod)
    return config_mod


def _reset_env(monkeypatch):
    for var in [
        "CLOWDER_ENABLED",
        "RHSM_TOPIC",
        "MAX_HOSTS_PER_REP",
        "QPC_PROCESSING_ENABLED",
        "QPC_HOSTS_TRANSFORMATION_ENABLED",
        "DISCOVERY_HOST_TTL",
        "SATELLITE_HOST_TTL",
        "BYPASS_PAYLOAD_EXPIRATION",
        "ENABLED_HANDLERS",
    ]:
        monkeypatch.delenv(var, raising=False)


def _cleanup_config(monkeypatch):
    """Leave the module in its default state so later tests/files that import it
    live (without reloading) don't inherit whatever override the previous test set.
    Mirrors `_cleanup_telemetry` in test_telemetry.py.
    """
    _reset_env(monkeypatch)
    import src.puptoo.utils.config as config_mod

    importlib.reload(config_mod)


@pytest.fixture(autouse=True)
def _clean_config_env(monkeypatch):
    """Reset config env vars before every test and restore module state after,
    so cleanup can't be missed by a future test that forgets to call
    `_cleanup_config` explicitly. Applies uniformly regardless of whether the
    test actually overrides anything.
    """
    _reset_env(monkeypatch)
    yield
    _cleanup_config(monkeypatch)


# --- Defaults (no env vars set) ---


def test_max_hosts_per_rep_default(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.MAX_HOSTS_PER_REP == 10000


def test_qpc_processing_enabled_default_true(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.QPC_PROCESSING_ENABLED is True


def test_qpc_hosts_transformation_enabled_default_true(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.QPC_HOSTS_TRANSFORMATION_ENABLED is True


def test_discovery_host_ttl_default(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.DISCOVERY_HOST_TTL == "29"


def test_satellite_host_ttl_default(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.SATELLITE_HOST_TTL == "29"


def test_bypass_payload_expiration_default_false(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.BYPASS_PAYLOAD_EXPIRATION is False


def test_enabled_handlers_default_none_accepts_all(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.ENABLED_HANDLERS is None
    assert config_mod.RHSM_ONLY is False


# --- Overrides via env var ---


def test_max_hosts_per_rep_override(monkeypatch):
    config_mod = _reload_config(monkeypatch, {"MAX_HOSTS_PER_REP": "500"})
    assert config_mod.MAX_HOSTS_PER_REP == 500
    assert isinstance(config_mod.MAX_HOSTS_PER_REP, int)


@pytest.mark.parametrize(
    "env_value,expected",
    [
        ("false", False),
        ("False", False),
        ("no", False),
        ("true", True),
        ("yes", True),
        ("t", True),
        ("T", True),
        ("y", True),
    ],
)
def test_qpc_processing_enabled_override(monkeypatch, env_value, expected):
    config_mod = _reload_config(monkeypatch, {"QPC_PROCESSING_ENABLED": env_value})
    assert config_mod.QPC_PROCESSING_ENABLED is expected


@pytest.mark.parametrize(
    "env_value,expected",
    [
        ("false", False),
        ("False", False),
        ("no", False),
        ("true", True),
        ("yes", True),
        ("t", True),
        ("T", True),
        ("y", True),
    ],
)
def test_qpc_hosts_transformation_enabled_override(monkeypatch, env_value, expected):
    config_mod = _reload_config(
        monkeypatch, {"QPC_HOSTS_TRANSFORMATION_ENABLED": env_value}
    )
    assert config_mod.QPC_HOSTS_TRANSFORMATION_ENABLED is expected


def test_discovery_host_ttl_override(monkeypatch):
    config_mod = _reload_config(monkeypatch, {"DISCOVERY_HOST_TTL": "45"})
    assert config_mod.DISCOVERY_HOST_TTL == "45"


def test_satellite_host_ttl_override(monkeypatch):
    config_mod = _reload_config(monkeypatch, {"SATELLITE_HOST_TTL": "60"})
    assert config_mod.SATELLITE_HOST_TTL == "60"


@pytest.mark.parametrize(
    "env_value,expected",
    [
        ("true", True),
        ("yes", True),
        ("t", True),
        ("y", True),
        ("false", False),
        ("no", False),
    ],
)
def test_bypass_payload_expiration_override(monkeypatch, env_value, expected):
    config_mod = _reload_config(monkeypatch, {"BYPASS_PAYLOAD_EXPIRATION": env_value})
    assert config_mod.BYPASS_PAYLOAD_EXPIRATION is expected


def test_enabled_handlers_parses_comma_separated_list(monkeypatch):
    config_mod = _reload_config(
        monkeypatch, {"ENABLED_HANDLERS": "advisor,compliance,malware-detection"}
    )
    assert config_mod.ENABLED_HANDLERS == ["advisor", "compliance", "malware-detection"]


def test_enabled_handlers_strips_whitespace(monkeypatch):
    config_mod = _reload_config(
        monkeypatch, {"ENABLED_HANDLERS": "advisor, compliance , qpc"}
    )
    assert config_mod.ENABLED_HANDLERS == ["advisor", "compliance", "qpc"]


def test_enabled_handlers_single_value(monkeypatch):
    config_mod = _reload_config(monkeypatch, {"ENABLED_HANDLERS": "qpc"})
    assert config_mod.ENABLED_HANDLERS == ["qpc"]
    assert config_mod.RHSM_ONLY is False


def test_rhsm_handler_runs_on_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    config_mod = _reload_config(monkeypatch, {"ENABLED_HANDLERS": " rhsm "})
    assert config_mod.ENABLED_HANDLERS == ["rhsm"]
    assert config_mod.RHSM_ONLY is True


def test_rhsm_handler_cannot_be_combined(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="cannot be combined with other handlers"):
        _reload_config(monkeypatch, {"ENABLED_HANDLERS": "qpc, rhsm"})


def test_enabled_handlers_filters_empty_entries(monkeypatch):
    config_mod = _reload_config(
        monkeypatch, {"ENABLED_HANDLERS": "advisor,,compliance,  ,"}
    )
    assert config_mod.ENABLED_HANDLERS == ["advisor", "compliance"]


def test_enabled_handlers_empty_string_is_none(monkeypatch):
    config_mod = _reload_config(monkeypatch, {"ENABLED_HANDLERS": ""})
    assert config_mod.ENABLED_HANDLERS is None


def test_enabled_handlers_whitespace_only_is_none(monkeypatch):
    config_mod = _reload_config(monkeypatch, {"ENABLED_HANDLERS": "   "})
    assert config_mod.ENABLED_HANDLERS is None


# --- log_config() picks up the new vars (AC: "Logged by log_config() when puptoo starts") ---


def test_log_config_logs_new_variables(monkeypatch, caplog):
    config_mod = _reload_config(
        monkeypatch, {"ENABLED_HANDLERS": "qpc", "MAX_HOSTS_PER_REP": "5"}
    )

    with caplog.at_level("INFO", logger=config_mod.APP_NAME):
        config_mod.log_config()

    messages = " ".join(caplog.messages)
    for var_name in [
        "MAX_HOSTS_PER_REP",
        "QPC_PROCESSING_ENABLED",
        "QPC_HOSTS_TRANSFORMATION_ENABLED",
        "DISCOVERY_HOST_TTL",
        "SATELLITE_HOST_TTL",
        "BYPASS_PAYLOAD_EXPIRATION",
        "ENABLED_HANDLERS",
    ]:
        assert var_name in messages


# --- No impact on existing config variables (AC) ---


def test_existing_config_variables_unaffected(monkeypatch):
    config_mod = _reload_config(monkeypatch, {})
    assert config_mod.APP_NAME == "insights-puptoo"
    assert config_mod.GROUP_ID == "insights-puptoo"
    assert config_mod.INVENTORY_TOPIC == "platform.inventory.host-ingress"
    assert config_mod.KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE == 2097152


def test_rhsm_topic_without_clowder(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _reload_config(monkeypatch, {}).RHSM_TOPIC == (
        "platform.upload-processor.rhsm-host-records"
    )
    assert _reload_config(monkeypatch, {"RHSM_TOPIC": "local-rhsm"}).RHSM_TOPIC == (
        "local-rhsm"
    )


@pytest.mark.parametrize(
    ("clowder_topic", "override", "expected"),
    [
        ("resolved-rhsm", None, "resolved-rhsm"),
        (None, None, "platform.upload-processor.rhsm-host-records"),
        ("resolved-rhsm", "override-rhsm", "override-rhsm"),
    ],
)
def test_rhsm_topic_with_clowder(
    monkeypatch: pytest.MonkeyPatch,
    clowder_topic: str | None,
    override: str | None,
    expected: str,
) -> None:
    topics = {
        name: SimpleNamespace(name=name)
        for name in (
            "platform.upload.announce",
            "platform.inventory.host-ingress-p1",
            "platform.upload.validation",
            "platform.payload-status",
        )
    }
    if clowder_topic is not None:
        topics["platform.upload-processor.rhsm-host-records"] = SimpleNamespace(
            name=clowder_topic
        )
    loaded_config = SimpleNamespace(
        kafka=SimpleNamespace(brokers=[SimpleNamespace(hostname="kafka", port=9092)]),
        metricsPort=8000,
        logging=SimpleNamespace(cloudwatch=SimpleNamespace(logGroup="test")),
        objectStore=SimpleNamespace(
            hostname="minio",
            port=9000,
            tls=False,
            buckets=[SimpleNamespace(requestedName="test", accessKey="", secretKey="")],
        ),
        inMemoryDb=SimpleNamespace(hostname="redis", port=6379),
    )
    monkeypatch.setattr(app_common_python, "LoadedConfig", loaded_config)
    monkeypatch.setattr(app_common_python, "KafkaTopics", topics)
    if override is not None:
        monkeypatch.setenv("RHSM_TOPIC", override)

    config_mod = _reload_config(monkeypatch, {"CLOWDER_ENABLED": "true"})
    assert config_mod.RHSM_TOPIC == expected


# --- RHINENG-30160: log_config() must not leak secrets at INFO ---


def test_log_config_redacts_redis_password(monkeypatch, caplog):
    config_mod = _reload_config(monkeypatch, {"REDIS_PASSWORD": "super-secret-pw"})

    with caplog.at_level("INFO", logger=config_mod.APP_NAME):
        config_mod.log_config()

    messages = " ".join(caplog.messages)
    assert "super-secret-pw" not in messages


def test_log_config_still_redacts_aws_credentials(monkeypatch, caplog):
    config_mod = _reload_config(
        monkeypatch,
        {
            "STORAGE_ACCESS_KEY": "aki-real-value",
            "STORAGE_SECRET_KEY": "sak-real-value",
        },
    )

    with caplog.at_level("INFO", logger=config_mod.APP_NAME):
        config_mod.log_config()

    messages = " ".join(caplog.messages)
    assert "aki-real-value" not in messages
    assert "sak-real-value" not in messages


def test_log_config_never_logs_raw_kafka_broker_via_generic_loop(monkeypatch, caplog):
    config_mod = _reload_config(monkeypatch, {})

    with caplog.at_level("INFO", logger=config_mod.APP_NAME):
        config_mod.log_config()

    for record in caplog.records:
        assert record.args != ("KAFKA_BROKER", config_mod.KAFKA_BROKER)
