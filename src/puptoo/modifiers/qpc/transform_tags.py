from ..base import Modifier

_MAX_TAG_VALUE_LENGTH = 250


class TransformTags(Modifier):
    def run(self, host, transformed_obj, **kwargs):
        tags = host.get("tags")
        if not tags:
            return

        modified = False
        for tag in tags:
            value = tag.get("value")
            if value is None:
                continue

            if isinstance(value, bool):
                value = str(value).lower()
                modified = True
            elif not isinstance(value, str):
                value = str(value)
                modified = True

            # The cap applies to every value after coercion, whatever its
            # source type, as in yuptoo.
            if len(value) > _MAX_TAG_VALUE_LENGTH:
                value = f"Original value exceeds {_MAX_TAG_VALUE_LENGTH} characters."
                modified = True

            tag["value"] = value

        if modified:
            transformed_obj["modified"].append("tags")
