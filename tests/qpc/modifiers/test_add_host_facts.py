import uuid
from datetime import datetime, timedelta, timezone

from src.puptoo.modifiers.qpc.add_host_facts import (
    DISCOVERY_HOST_TTL,
    SATELLITE_HOST_TTL,
    AddHostFacts,
)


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


def test_get_stale_time():
    current_time = datetime.now(timezone.utc)
    stale_time = current_time + timedelta(hours=int(SATELLITE_HOST_TTL))
    expected = stale_time.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    request_obj = {"source": "satellite"}
    actual = AddHostFacts().get_stale_time(request_obj)
    assert expected[:13] == actual[:13]


def test_get_stale_time_non_satellite():
    current_time = datetime.now(timezone.utc)
    stale_time = current_time + timedelta(hours=DISCOVERY_HOST_TTL)
    expected = stale_time.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    request_obj = {"source": "yupana"}
    actual = AddHostFacts().get_stale_time(request_obj)
    # Compare through the hour. The previous [:-13] slice compared the date
    # only, so a wrong TTL under 24h adrift passed on most runs.
    assert expected[:13] == actual[:13]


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
    satellite = next(e for e in host["facts"] if e["namespace"] == "satellite")
    assert satellite["facts"]["virtual_host_uuid"] == (
        "d1c2b3a4-0000-1111-2222-333344445555"
    )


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
    expected = (datetime.now(timezone.utc) + timedelta(hours=29)).strftime(
        "%Y-%m-%dT%H:%M:%S.%f"
    )[:-3] + "Z"

    for source in ("satellite", "discovery", "yupana"):
        actual = AddHostFacts().get_stale_time({"source": source})
        assert actual[:13] == expected[:13], f"wrong TTL bucket for {source!r}"
