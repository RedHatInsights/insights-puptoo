import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from freezegun import freeze_time

from src.puptoo.modifiers.qpc.add_host_facts import (
    DISCOVERY_HOST_TTL,
    SATELLITE_HOST_TTL,
    AddHostFacts,
)

# A fixed instant for the stale-time tests. Adding 29h crosses midnight, so
# the date arithmetic is exercised rather than assumed.
FROZEN_NOW = "2026-06-15T10:30:00Z"


def test_add_host_facts():
    uuid1 = str(uuid.uuid4())
    b64_identity = (
        "eyJpZGVudGl0eSI6IHsiYWNjb3VudF9udW1iZXIiOiAic3lzYWNjb3VudCIsICJ0eXBlIjogIlN5c3R"
        "lbSIsICJhdXRoX3R5cGUiOiAiY2VydC1hdXRoIiwgInN5c3RlbSI6IHsiY24iOiAiMWIzNmIyMGYtN2"
        "ZhMC00NDU0LWE2ZDItMDA4Mjk0ZTA2Mzc4IiwgImNlcnRfdHlwZSI6ICJzeXN0ZW0ifSwgImludGVyb"
        "mFsIjogeyJvcmdfaWQiOiAiMzM0MDg1MSIsICJhdXRoX3RpbWUiOiA2MzAwfX19"
    )
    host = {
        "display_name": "test.example.com",
        "yupana_host_id": uuid1,
        "report_slice_id": uuid1,
        "system_profile": {},
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {
        "b64_identity": b64_identity,
        "account": "123",
        "org_id": "123",
        "report_platform_id": "123",
        "source": "satellite",
        "request_id": uuid1,
    }
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)
    assert host["facts"][0]["namespace"] == "yupana"
    assert host["reporter"] == "satellite"
    assert "facts" in transformed_obj["modified"]


def _expected_stale_time(hours):
    """Only valid under freeze_time: both clocks must read the same instant."""
    stale_time = datetime.now(timezone.utc) + timedelta(hours=hours)
    return stale_time.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@freeze_time(FROZEN_NOW)
def test_get_stale_time():
    # Freezing the clock lets this compare the whole timestamp. The earlier
    # [:13] slice compared only through the hour, so it both masked sub-hour
    # drift and failed spuriously when the two now() calls straddled an hour.
    actual = AddHostFacts().get_stale_time({"source": "satellite"})
    assert actual == _expected_stale_time(SATELLITE_HOST_TTL)


@freeze_time(FROZEN_NOW)
def test_get_stale_time_non_satellite():
    actual = AddHostFacts().get_stale_time({"source": "yupana"})
    assert actual == _expected_stale_time(DISCOVERY_HOST_TTL)


def test_preserves_original_subscription_manager_id():
    original_sub_id = "b027bc22-b0da-47d3-b8b7-821d1a63feb5"
    host = {
        "subscription_manager_id": original_sub_id,
        "yupana_host_id": str(uuid.uuid4()),
        "report_slice_id": str(uuid.uuid4()),
        "system_profile": {},
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {
        "account": "123",
        "org_id": "456",
        "source": "satellite",
        "report_platform_id": "789",
    }
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)
    assert host["subscription_manager_id"] == original_sub_id


def test_falls_back_to_yupana_host_id_when_no_subscription_manager_id():
    yupana_id = str(uuid.uuid4())
    host = {
        "yupana_host_id": yupana_id,
        "report_slice_id": str(uuid.uuid4()),
        "system_profile": {},
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {
        "account": "123",
        "org_id": "456",
        "source": "discovery",
        "report_platform_id": "789",
    }
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)
    assert host["subscription_manager_id"] == yupana_id


def test_run_without_system_profile():
    host = {
        "yupana_host_id": "abc",
        "report_slice_id": "def",
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {
        "account": "123",
        "org_id": "456",
        "source": "yupana",
        "report_platform_id": "789",
    }
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)
    # RHINENG-34935: reporter is normalised, so a non-"discovery" source such
    # as "yupana" collapses to "satellite", matching the yuptoo behaviour this
    # path replaced. Previously the raw source was passed through to HBI.
    assert host["reporter"] == "satellite"
    assert host["org_id"] == "456"
    assert "owner_id" not in host.get("system_profile", {})
    assert "facts" in transformed_obj["modified"]


def _namespaces(host):
    return {entry["namespace"] for entry in host["facts"]}


def test_preserves_incoming_satellite_facts_namespace():
    """RHINENG-34935: the yupana namespace is appended, not substituted."""
    host = {
        "yupana_host_id": str(uuid.uuid4()),
        "report_slice_id": str(uuid.uuid4()),
        "system_profile": {},
        "facts": [
            {
                "namespace": "satellite",
                "facts": {
                    "virtual_host_uuid": "d1c2b3a4-0000-1111-2222-333344445555",
                    "satellite_instance_id": "9f8e7d6c-aaaa-bbbb-cccc-ddddeeeeffff",
                },
            }
        ],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {
        "account": "123",
        "org_id": "456",
        "source": "satellite",
        "report_platform_id": "789",
    }
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)

    assert _namespaces(host) == {"satellite", "yupana"}
    # Assert the whole payload, not just one key: keeping the namespace while
    # dropping satellite_instance_id is exactly the loss this fix prevents.
    satellite = next(e for e in host["facts"] if e["namespace"] == "satellite")
    assert satellite["facts"] == {
        "virtual_host_uuid": "d1c2b3a4-0000-1111-2222-333344445555",
        "satellite_instance_id": "9f8e7d6c-aaaa-bbbb-cccc-ddddeeeeffff",
    }


def test_preserves_multiple_incoming_facts_namespaces():
    """Any pre-existing namespace survives, not just satellite."""
    host = {
        "yupana_host_id": str(uuid.uuid4()),
        "report_slice_id": str(uuid.uuid4()),
        "system_profile": {},
        "facts": [
            {"namespace": "satellite", "facts": {"virtual_host_uuid": "abc"}},
            {"namespace": "rhsm", "facts": {"orgId": "456"}},
        ],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {"source": "satellite", "org_id": "456", "account": "123"}
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)

    assert _namespaces(host) == {"satellite", "rhsm", "yupana"}
    by_namespace = {entry["namespace"]: entry["facts"] for entry in host["facts"]}
    assert by_namespace["satellite"] == {"virtual_host_uuid": "abc"}
    assert by_namespace["rhsm"] == {"orgId": "456"}


def test_normalises_reporter_when_source_is_capitalised():
    """metadata.json ships "Satellite"; HBI must still see "satellite"."""
    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {"source": "Satellite", "org_id": "456", "account": "123"}
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)

    assert host["reporter"] == "satellite"


def test_normalises_reporter_for_unrecognised_source():
    """source is uncontrolled customer input; only two values may reach HBI."""
    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {"source": "not-a-real-source", "org_id": "456", "account": "123"}
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)

    assert host["reporter"] == "satellite"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("discovery", "discovery"),
        ("Discovery", "discovery"),
        ("DISCOVERY", "discovery"),
        ("Satellite", "satellite"),
        ("satellite", "satellite"),
        (" Satellite ", "satellite"),
        ("qpc", "satellite"),
        (None, "satellite"),
    ],
)
def test_reporter_matching_is_case_insensitive(source, expected):
    """Casing differs by producer: Satellite ships "Satellite", Discovery
    ships "discovery" (confirmed with Mirek Dlugosz, 2026-12-10). IoP casing
    is unknown, so match case-insensitively rather than relying on it.
    """
    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    AddHostFacts().run(host, transformed_obj, request_obj={"source": source})

    assert host["reporter"] == expected


@pytest.mark.parametrize("source", ["discovery", "Discovery", "satellite", "Satellite"])
def test_known_sources_do_not_warn(caplog, source):
    """Satellite ships title-case on every upload, so folding must happen
    before the check or this would log once per host.
    """
    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    with caplog.at_level(logging.WARNING):
        AddHostFacts().run(host, transformed_obj, request_obj={"source": source})

    assert "Unrecognised QPC report source" not in caplog.text


@pytest.mark.parametrize("source", ["qpc", "not-a-real-source", None])
def test_unrecognised_source_warns_and_still_reports_satellite(caplog, source):
    """Backwards compatible by agreement with Mirek Dlugosz (2026-12-10):
    an unknown source is not rejected, but it is logged so the values
    actually arriving can be reviewed.
    """
    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    with caplog.at_level(logging.WARNING):
        AddHostFacts().run(host, transformed_obj, request_obj={"source": source})

    assert host["reporter"] == "satellite"
    assert "Unrecognised QPC report source" in caplog.text


def test_discovery_source_is_preserved():
    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    request_obj = {"source": "discovery", "org_id": "456", "account": "123"}
    AddHostFacts().run(host, transformed_obj, request_obj=request_obj)

    assert host["reporter"] == "discovery"


def test_both_ttls_are_29_hours():
    """RHINENG-34935: 26280h/26h was unintended (confirmed with the #887 author).

    yuptoo used 29 for both, mirroring HBI's CONVENTIONAL_TIME_TO_STALE_SECONDS
    of 104400 seconds.
    """
    expected = _expected_stale_time(29)

    for source in ("satellite", "discovery", "yupana"):
        actual = AddHostFacts().get_stale_time({"source": source})
        assert actual == expected, f"wrong TTL for {source!r}"


@freeze_time(FROZEN_NOW)
@pytest.mark.parametrize("source", ["Satellite", "Discovery", "not-a-real-source"])
def test_ttl_follows_the_reporter_actually_sent(monkeypatch, source):
    """The TTL must match the reporter HBI receives, however `source` is spelled.

    Reporter and TTL were derived from `source` by two different exact-match
    comparisons, so a title-case or unrecognised value could be reported as
    "satellite" while taking the Discovery TTL. Both default to 29, which hid
    it; this change exposes them as independent deployment parameters, so the
    divergence is pinned shut here rather than left to a future override.
    """
    monkeypatch.setattr(
        "src.puptoo.modifiers.qpc.add_host_facts.SATELLITE_HOST_TTL", 29
    )
    monkeypatch.setattr("src.puptoo.modifiers.qpc.add_host_facts.DISCOVERY_HOST_TTL", 1)

    host = {"yupana_host_id": "abc", "report_slice_id": "def", "system_profile": {}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    AddHostFacts().run(host, transformed_obj, request_obj={"source": source})

    ttl = 29 if host["reporter"] == "satellite" else 1
    assert host["stale_timestamp"] == _expected_stale_time(ttl)


@pytest.mark.parametrize(
    "malformed", [{"namespace": "satellite"}, "satellite", 42], ids=repr
)
def test_malformed_incoming_facts_does_not_abort_the_slice(malformed):
    """A truthy non-list `facts` must not raise.

    `has_canonical_facts` does not inspect `facts`, and the modifier loop in
    report_processor has no per-host error handling, so an exception raised
    here would abort every remaining host in the slice, not just this one.
    """
    host = {
        "yupana_host_id": "abc",
        "report_slice_id": "def",
        "system_profile": {},
        "facts": malformed,
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    AddHostFacts().run(host, transformed_obj, request_obj={"source": "satellite"})

    assert _namespaces(host) == {"yupana"}
