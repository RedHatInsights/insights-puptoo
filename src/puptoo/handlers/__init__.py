from .base import BaseHandler
from ..utils import config

_REGISTRY: dict[str, type[BaseHandler]] = {}


def handler(service: str):
    """Class decorator that registers a handler for a service type."""

    def decorator(cls: type[BaseHandler]) -> type[BaseHandler]:
        _REGISTRY[service] = cls
        return cls

    return decorator


def register(service: str, handler_cls: type[BaseHandler]) -> None:
    _REGISTRY[service] = handler_cls


def get_handler(service: str) -> BaseHandler | None:
    enabled_handlers = config.ENABLED_HANDLERS
    if enabled_handlers is None and service == "rhsm":
        return None
    if enabled_handlers is not None and service not in enabled_handlers:
        return None
    handler_cls = _REGISTRY.get(service)
    if handler_cls is None:
        return None
    return handler_cls()


from . import advisor, compliance, qpc, rhsm  # noqa: E402, F401


def is_known_service(service: str) -> bool:
    return service in _REGISTRY
