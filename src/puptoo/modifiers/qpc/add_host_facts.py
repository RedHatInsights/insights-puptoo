import json
import logging
import os
from base64 import b64decode
from datetime import datetime, timedelta, timezone

from ..base import Modifier

logger = logging.getLogger(__name__)

# Both default to 29 hours, mirroring HBI's CONVENTIONAL_TIME_TO_STALE_SECONDS
# (104400) and matching the yuptoo implementation this path replaced. Same env
# var names as utils/config.py, so a deployment override applies consistently.
SATELLITE_HOST_TTL = int(os.getenv("SATELLITE_HOST_TTL", "29"))
DISCOVERY_HOST_TTL = int(os.getenv("DISCOVERY_HOST_TTL", "29"))


def _normalised_reporter(source):
    """Collapse the report source to the two values HBI expects.

    "source" comes straight from the uploaded metadata.json and is not
    validated, so without this an arbitrary customer-supplied string reaches
    HBI's reporter field. Mirrors the yuptoo behaviour this path replaced.
    """
    return "discovery" if source == "discovery" else "satellite"


class AddHostFacts(Modifier):
    def get_stale_time(self, request_obj):
        source = request_obj.get("source", "")
        if source == "satellite":
            ttl = SATELLITE_HOST_TTL
        else:
            ttl = DISCOVERY_HOST_TTL
        stale_time = datetime.now(timezone.utc) + timedelta(hours=ttl)
        return stale_time.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def run(self, host, transformed_obj, **kwargs):
        request_obj = kwargs.get("request_obj", {})

        host["reporter"] = _normalised_reporter(request_obj.get("source"))
        host["org_id"] = request_obj.get("org_id")
        host["stale_timestamp"] = self.get_stale_time(request_obj)

        b64_identity = request_obj.get("b64_identity")
        if b64_identity:
            try:
                identity = json.loads(b64decode(b64_identity).decode("utf-8"))
                system = identity.get("identity", {}).get("system", {})
                owner_id = system.get("cn")
                if owner_id and host.get("system_profile") is not None:
                    host["system_profile"]["owner_id"] = owner_id
            except Exception:
                logger.debug(
                    "Failed to decode b64_identity, skipping owner_id extraction"
                )

        if not host.get("subscription_manager_id"):
            yupana_host_id = host.get("yupana_host_id")
            if yupana_host_id:
                host["subscription_manager_id"] = yupana_host_id

        facts = {
            "namespace": "yupana",
            "facts": {
                "yupana_host_id": host.get("yupana_host_id"),
                "report_platform_id": request_obj.get("report_platform_id"),
                "report_slice_id": host.get("report_slice_id"),
                "source": request_obj.get("source"),
                "account": request_obj.get("account"),
            },
        }
        host_facts = host.get("facts") or []
        host_facts.append(facts)
        host["facts"] = host_facts
        transformed_obj["modified"].append("facts")

        host.pop("yupana_host_id", None)
        host.pop("report_slice_id", None)
