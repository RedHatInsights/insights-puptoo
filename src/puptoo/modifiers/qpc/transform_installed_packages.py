import json
import logging
import os
import sys

from insights.parsers.installed_rpms import InstalledRpm

from ..base import Modifier

logger = logging.getLogger(__name__)

KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE = int(
    os.getenv("KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE", 2097152)
)


class TransformInstalledPackages(Modifier):
    def run(self, host, transformed_obj, **kwargs):
        sp = host.get("system_profile", {})
        installed_packages = sp.get("installed_packages")
        if not installed_packages:
            return

        msg_size = sys.getsizeof(json.dumps(host))
        if msg_size > KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE:
            del sp["installed_packages"]
            tags = host.get("tags")
            if not isinstance(tags, list):
                tags = []
            tags.append(
                {
                    "namespace": "report_slice_preprocessor",
                    "key": "package_list_truncated",
                    "value": "True",
                }
            )
            host["tags"] = tags
            transformed_obj["removed"].append("installed_packages")
            return

        try:
            new_packages = []
            for pkg in installed_packages:
                rpm = InstalledRpm.from_package(pkg)
                epoch = rpm.epoch if rpm.epoch is not None else "0"
                nevra = f"{rpm.name}-{epoch}:{rpm.version}-{rpm.release}"
                # Arch-less packages (e.g. gpg-pubkey) have arch=None; emit
                # them without a suffix, as `rpm -qa` does, never ".None".
                if rpm.arch:
                    nevra = f"{nevra}.{rpm.arch}"
                new_packages.append(nevra)
            sp["installed_packages"] = new_packages
            transformed_obj["modified"].append(
                "installed_packages: prepending default epoch of 0 when missing"
            )
        except Exception as e:
            del sp["installed_packages"]
            transformed_obj["removed"].append(
                f"installed_packages: prepending default epoch failure: {e}"
            )
