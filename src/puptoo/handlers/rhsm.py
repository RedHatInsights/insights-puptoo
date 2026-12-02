import logging
from collections.abc import Callable

from ..feature_flags import get_flag_value
from . import handler
from .base import BaseHandler

logger: logging.Logger = logging.getLogger(__name__)


@handler("rhsm")
class RHSMHandler(BaseHandler):
    def handle(
        self,
        msg: dict[str, object],
        service: str,
        extra: dict[str, object],
        *,
        send_message: Callable[[str, dict[str, object], dict[str, object]], None]
        | None,
    ) -> None:
        if not get_flag_value("puptoo.rhsm-processing-enabled"):
            logger.debug("RHSM processing disabled; skipping record", extra=extra)
            return

        # Host mapping and publication will be added later.
        logger.info(
            "Received RHSM record [org_id=%(org_id)s request_id=%(request_id)s "
            "trigger=%(trigger)s]",
            extra,
            extra=extra,
        )
