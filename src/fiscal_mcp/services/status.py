from typing import Any

from ..core.errors import to_plain
from ..core.registry import Environment, Registry
from ..core.transport import build_client, call_service


def service_status(
    registry: Registry,
    service: str,
    environment: Environment,
    wsdl_cache_ttl: int = 86400,
) -> dict[str, Any]:
    """Ask a service whether it is up, with its dummy method. Needs no certificate."""
    client, transport = build_client(registry.service(service).url(environment), wsdl_cache_ttl)
    method = next((m for m in client.service._binding._operations if m.lower().endswith("dummy")), None)
    if method is None:
        raise ValueError(f"The service {service} has no dummy method")
    result = call_service(client, transport, method, {})
    return {"service": service, "environment": environment.value, "status": to_plain(result.response)}
