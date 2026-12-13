"""What a service offers, read from its WSDL, and the credentials each method takes.

The WSDL is the contract: names, types and cardinality come from zeep. The only
knowledge added here is which elements carry the credentials and which methods
only read.
"""

import re
from typing import Any

from zeep import Client
from zeep.xsd import ComplexType

from .wsaa import Ticket

# top-level elements that hold the credentials block, and the credentials themselves
AUTH_BLOCKS = {
    "auth",
    "authrequest",
    "credencial",
    "autentica",
    "argautentica",
    "argwsautenticacionempresa",
}
CREDENTIALS = {"token", "sign", "cuit", "cuitrepresentada", "cuitempresaconectada"}

# fail-closed: a method not matching stays blocked, so a new one that issues is not called by mistake
READ_METHOD = re.compile(
    r"(get|consultar|obtener|dummy|ultimoautorizado|totxrequest|check_permiso)", re.IGNORECASE
)

MAX_DEPTH = 12


def is_read_method(method: str) -> bool:
    return bool(READ_METHOD.search(method))


def _input_elements(client: Client, method: str) -> list[tuple[str, Any]]:
    operations = client.service._binding._operations
    if method not in operations:
        raise KeyError(f"Unknown method '{method}'. Available: {', '.join(sorted(operations))}")
    body = operations[method].input.body
    if body is None:
        return []
    return list(body.type.elements)


def _is_auth_block(name: str) -> bool:
    return name.lower() in AUTH_BLOCKS


def _is_credential(name: str) -> bool:
    return name.lower() in CREDENTIALS


def _describe_element(name: str, element: Any, depth: int = 0) -> dict[str, Any]:
    max_occurs = element.max_occurs
    node: dict[str, Any] = {
        "name": name,
        "type": element.type.name or "",
        "required": (element.min_occurs or 0) >= 1,
    }
    if max_occurs == "unbounded" or (isinstance(max_occurs, int) and max_occurs > 1):
        node["list"] = True
    if isinstance(element.type, ComplexType) and depth < MAX_DEPTH:
        node["children"] = [
            _describe_element(child_name, child, depth + 1) for child_name, child in element.type.elements
        ]
    return node


def operations(client: Client, read_only_service: bool = False) -> list[dict[str, Any]]:
    """Methods of a service, telling which ones only read."""
    return [
        {"method": name, "read_only": read_only_service or is_read_method(name)}
        for name in sorted(client.service._binding._operations)
    ]


def describe_operation(client: Client, method: str, read_only_service: bool = False) -> dict[str, Any]:
    """Parameters of a method, without the credentials: the server fills them."""
    params = []
    for name, element in _input_elements(client, method):
        if _is_credential(name):
            continue
        node = _describe_element(name, element)
        if _is_auth_block(name):
            # some methods take their parameters inside the credentials block
            children = [c for c in node.get("children", []) if not _is_credential(c["name"])]
            if not children:
                continue
            node["children"] = children
            node["note"] = "Bloque de credenciales: el server completa el token, la firma y el CUIT"
        params.append(node)
    return {"method": method, "read_only": read_only_service or is_read_method(method), "params": params}


def _credential(name: str, ticket: Ticket, cuit: str) -> str:
    lowered = name.lower()
    if lowered == "token":
        return ticket.token
    if lowered == "sign":
        return ticket.sign
    return cuit


def with_credentials(
    client: Client, method: str, params: dict[str, Any], ticket: Ticket, cuit: str
) -> dict[str, Any]:
    """The parameters of a call, with the credentials where the method expects them."""
    payload = dict(params)
    for name, element in _input_elements(client, method):
        if _is_credential(name):
            payload[name] = _credential(name, ticket, cuit)
        elif _is_auth_block(name):
            block = dict(payload.get(name) or {})
            for child_name, _child in element.type.elements:
                if _is_credential(child_name):
                    block[child_name] = _credential(child_name, ticket, cuit)
            payload[name] = block
    return payload
