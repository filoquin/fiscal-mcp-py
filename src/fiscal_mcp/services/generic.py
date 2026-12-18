"""Any method of a service, as its WSDL defines it: describe it and call it."""

from typing import Any

from ..core.errors import AccessDenied, FiscalWsError, to_plain
from ..core.registry import WSAA_CODE, Environment, Registry
from ..core.transport import build_client
from ..core.wsdl import describe_operation, is_read_method, operations
from ..stores.clients import Client
from .sessions import SessionService


def _service_url(registry: Registry, service: str, environment: Environment) -> str:
    if service == WSAA_CODE:
        raise ValueError("WSAA is reached through login")
    return registry.service(service).url(environment)


def describe(
    registry: Registry,
    service: str,
    method: str | None = None,
    environment: Environment = Environment.HOMOLOGATION,
    wsdl_cache_ttl: int = 86400,
) -> dict[str, Any]:
    """The methods of a service, or the parameters of one of them."""
    soap_client, _transport = build_client(_service_url(registry, service, environment), wsdl_cache_ttl)
    read_only = registry.service(service).read_only
    if method is None:
        return {"service": service, "methods": operations(soap_client, read_only)}
    return {"service": service, **describe_operation(soap_client, method, read_only)}


def call(
    sessions: SessionService,
    client: Client,
    session_id: str,
    service: str,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call a read-only method and return the answer of ARCA as it comes, errors included."""
    if service == WSAA_CODE:
        raise ValueError("WSAA is reached through login")
    if not (sessions.registry.service(service).read_only or is_read_method(method)):
        raise AccessDenied(
            f"{method} is not a read-only method: what has an effect in ARCA goes through its own tool, "
            "never a generic call"
        )
    try:
        result = sessions.call_method(client, session_id, service, method, params or {})
    except FiscalWsError as error:
        # zeep raises TypeError for a parameter the method does not have
        if not isinstance(error.__cause__, TypeError):
            raise
        raise FiscalWsError(
            f"{error}. Check the parameters with describe('{service}', '{method}')"
        ) from error
    return {"service": service, "method": method, "response": to_plain(result.response)}
