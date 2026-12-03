import logging
from collections.abc import Callable

from ..feature_flags import get_flag_value
from . import handler
from .base import BaseHandler

logger = logging.getLogger(__name__)


@handler("rhsm")
class RHSMHandler(BaseHandler):
    def handle(
        self,
        msg: dict,
        service: str,
        extra: dict,
        *,
        send_message: Callable[[str, dict, dict], None],
    ) -> None:
        if not get_flag_value("puptoo.rhsm-processing-enabled"):
            logger.debug("RHSM processing disabled by feature flag", extra=extra)
            return

        logger.debug("RHSM processing enabled; received record", extra=extra)
