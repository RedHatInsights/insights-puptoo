"""Tests for the QPC config variables added to src.puptoo.utils.config.

RHINENG-29853 (TDD, this file) / RHINENG-27919 (implementation).
"""

import importlib
from pathlib import Path

import app_common_python
import pytest
from app_common_python.types import TopicConfig


def _reload_config(monkeypatch, env_overrides):
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)
    import src.puptoo.utils.config as config_mod

    importlib.reload(config_mod)
    return config_mod


def _reset_env(monkeypatch):
    for var in [
        "MAX_HOSTS_PER_REP",
        "QPC_PROCESSING_ENABLED",
        "QPC_HOSTS_TRANSFORMATION_ENABLED",
        "DISCOVERY_HOST_TTL",
        "SATELLITE_HOST_TTL",
        "BYPASS_PAYLOAD_EXPIRATION",
        "ENABLED_HANDLERS",
        "KAFKA_AUTO_COMMIT",
        "RHSM_TOPIC",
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


@pytest.mark.parametrize("handlers", ["qpc", "rhsm"])
def test_auto_commit_config_reflects_the_environment(
    monkeypatch: pytest.MonkeyPatch, handlers: str
) -> None:
    config_mod = _reload_config(
        monkeypatch, {"ENABLED_HANDLERS": handlers, "KAFKA_AUTO_COMMIT": "true"}
    )
    assert config_mod.KAFKA_AUTO_COMMIT is True


def test_rhsm_topic_legacy_default_and_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_mod = _reload_config(monkeypatch, {"CLOWDER_ENABLED": "false"})
    assert config_mod.RHSM_TOPIC == "platform.upload-processor.rhsm-host-records"
    config_mod = _reload_config(monkeypatch, {"RHSM_TOPIC": "custom.rhsm"})
    assert config_mod.RHSM_TOPIC == "custom.rhsm"
    config_mod = _reload_config(monkeypatch, {"RHSM_TOPIC": ""})
    assert config_mod.RHSM_TOPIC == ""


@pytest.mark.parametrize(
    "clowder_entry, override, resolved",
    [
        (None, None, "platform.upload-processor.rhsm-host-records"),
        ({}, None, "platform.upload-processor.rhsm-host-records"),
        ({"name": "resolved.rhsm"}, None, "resolved.rhsm"),
        ({"name": "resolved.rhsm"}, "", "resolved.rhsm"),
        ({"name": "resolved.rhsm"}, "custom.rhsm", "custom.rhsm"),
    ],
)
def test_rhsm_topic_clowder_resolution(
    monkeypatch: pytest.MonkeyPatch,
    clowder_entry: dict[str, object] | None,
    override: str | None,
    resolved: str,
) -> None:
    config_path = Path(__file__).resolve().parents[1] / "dev" / "cdappconfig.json"
    clowder = app_common_python.loadConfig(config_path)
    topics: dict[str, TopicConfig] = {
        topic.requestedName: topic for topic in clowder.kafka.topics
    }
    if clowder_entry is not None:
        rhsm_topic = "platform.upload-processor.rhsm-host-records"
        topics[rhsm_topic] = TopicConfig.dictToObject(
            {"requestedName": rhsm_topic, **clowder_entry}
        )

    with monkeypatch.context() as clowder_env:
        clowder_env.setattr(app_common_python, "LoadedConfig", clowder)
        clowder_env.setattr(app_common_python, "KafkaTopics", topics)
        env = {"CLOWDER_ENABLED": "true"}
        if override is not None:
            env["RHSM_TOPIC"] = override
        config_mod = _reload_config(clowder_env, env)
        assert config_mod.RHSM_TOPIC == resolved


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
