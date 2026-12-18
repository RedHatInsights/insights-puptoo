from unittest.mock import patch

from src.puptoo.modifiers.qpc.transform_installed_packages import (
    TransformInstalledPackages,
)

TRUNCATED_TAG = {
    "namespace": "report_slice_preprocessor",
    "key": "package_list_truncated",
    "value": "True",
}


def test_remove_installed_packages():
    host = {
        "system_profile": {"installed_packages": ["pkg1", "pkg2", "pkg3"]},
        "tags": [],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    with patch(
        "src.puptoo.modifiers.qpc.transform_installed_packages"
        ".KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE",
        0,
    ):
        TransformInstalledPackages().run(host, transformed_obj)
    assert len(transformed_obj["modified"]) == 0
    assert len(transformed_obj["removed"]) == 1
    assert "installed_packages" in transformed_obj["removed"]
    assert host["system_profile"].get("installed_packages", 0) == 0
    assert host["tags"] == [TRUNCATED_TAG]


def test_modify_installed_packages():
    host = {
        "system_profile": {
            "installed_packages": [
                "kmod-25-19.el8.x86_64",
                "subscription-manager-1.28.40-1.el8_9.x86_64",
                "openssl-1:1.1.1k-9.el8_7.x86_64",
                "kernel-4.18.0-513.5.1.el8_9.x86_64",
                "qemu-guest-agent-15:6.2.0-40.module+el8.9.0+20056+d9fb1ac3.1.x86_64",
                "lvm2-libs-8:2.03.14-13.el8_9.x86_64",
                "insights-client-3.2.2-1.el8_9.noarch",
            ]
        },
        "tags": [],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    TransformInstalledPackages().run(host, transformed_obj)
    assert len(transformed_obj["removed"]) == 0
    assert len(transformed_obj["modified"]) == 1
    assert (
        "installed_packages: prepending default epoch of 0 when missing"
        in transformed_obj["modified"]
    )
    assert len(host["system_profile"]["installed_packages"]) == 7
    assert host["system_profile"]["installed_packages"] == [
        "kmod-0:25-19.el8.x86_64",
        "subscription-manager-0:1.28.40-1.el8_9.x86_64",
        "openssl-1:1.1.1k-9.el8_7.x86_64",
        "kernel-0:4.18.0-513.5.1.el8_9.x86_64",
        "qemu-guest-agent-15:6.2.0-40.module+el8.9.0+20056+d9fb1ac3.1.x86_64",
        "lvm2-libs-8:2.03.14-13.el8_9.x86_64",
        "insights-client-0:3.2.2-1.el8_9.noarch",
    ]

    host = {
        "system_profile": {
            "installed_packages": [
                "openssl-1:1.1.1k-9.el8_7.x86_64",
                "openssh-server#$%^5.3p1$%^104.el6.x86_64",
                "kernel-4.18.0-513.5.1.el8_9.x86_64",
                "insights-client-3.2.2-1.el8_9.noarch",
            ]
        },
        "tags": [],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    TransformInstalledPackages().run(host, transformed_obj)
    assert len(transformed_obj["modified"]) == 0
    assert len(transformed_obj["removed"]) == 1
    assert (
        "installed_packages: prepending default epoch failure: "
        in transformed_obj["removed"][0]
    )
    assert "installed_packages" not in host["system_profile"]


def test_installed_packages_without_arch_has_no_none_suffix():
    host = {
        "system_profile": {
            "installed_packages": [
                "gpg-pubkey-fd431d51-4ae0493b",
                "bash-5.1.8-6.el9.x86_64",
            ]
        },
        "tags": [],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    TransformInstalledPackages().run(host, transformed_obj)
    assert transformed_obj["removed"] == []
    assert host["system_profile"]["installed_packages"] == [
        "gpg-pubkey-0:fd431d51-4ae0493b",
        "bash-0:5.1.8-6.el9.x86_64",
    ]
    assert not any("None" in p for p in host["system_profile"]["installed_packages"])


def test_oversized_packages_preserve_existing_tags():
    existing = {"namespace": "ns", "key": "k", "value": "v"}
    host = {
        "system_profile": {"installed_packages": ["bash-5.1.8-6.el9.x86_64"]},
        "tags": [existing],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    with patch(
        "src.puptoo.modifiers.qpc.transform_installed_packages"
        ".KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE",
        0,
    ):
        TransformInstalledPackages().run(host, transformed_obj)
    # Compare against a literal so in-place mutation of `existing` is detected.
    assert host["tags"] == [
        {"namespace": "ns", "key": "k", "value": "v"},
        TRUNCATED_TAG,
    ]


def test_oversized_packages_without_tags_key_creates_tag():
    host = {"system_profile": {"installed_packages": ["bash-5.1.8-6.el9.x86_64"]}}
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    with patch(
        "src.puptoo.modifiers.qpc.transform_installed_packages"
        ".KAFKA_PRODUCER_OVERRIDE_MAX_REQUEST_SIZE",
        0,
    ):
        TransformInstalledPackages().run(host, transformed_obj)
    assert host["tags"] == [TRUNCATED_TAG]


def test_normal_sized_packages_do_not_get_truncated_tag():
    host = {
        "system_profile": {"installed_packages": ["bash-5.1.8-6.el9.x86_64"]},
        "tags": [],
    }
    transformed_obj = {"removed": [], "modified": [], "missing_data": []}
    TransformInstalledPackages().run(host, transformed_obj)
    assert host["tags"] == []
