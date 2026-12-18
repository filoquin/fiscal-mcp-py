from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from zeep import Client

from fiscal_mcp.core.errors import AccessDenied
from fiscal_mcp.core.registry import load_registry
from fiscal_mcp.core.wsaa import Ticket
from fiscal_mcp.core.wsdl import describe_operation, is_read_method, operations, with_credentials
from fiscal_mcp.services import generic

WSDL = Path(__file__).parent / "fixtures" / "wsdl"
CUIT = "20313932975"
NOW = datetime.now().astimezone()
TICKET = Ticket("wsfe", "TOKEN", "SIGN", NOW, NOW + timedelta(hours=12))


@pytest.fixture(scope="module")
def clients() -> dict[str, Client]:
    return {path.stem: Client(str(path)) for path in WSDL.glob("*.wsdl")}


def find(params, name):
    return next(p for p in params if p["name"] == name)


def test_describe_hides_the_credentials(clients):
    params = describe_operation(clients["wsfe"], "FECompUltimoAutorizado")["params"]
    assert [p["name"] for p in params] == ["PtoVta", "CbteTipo"]
    assert find(params, "PtoVta") == {"name": "PtoVta", "type": "int", "required": True}


def test_describe_walks_the_tree(clients):
    params = describe_operation(clients["wsfe"], "FECAESolicitar")["params"]
    request = find(params, "FeCAEReq")
    detail = find(find(request["children"], "FeDetReq")["children"], "FECAEDetRequest")
    assert detail["list"] is True
    fields = {c["name"]: c for c in detail["children"]}
    assert fields["ImpTotal"]["required"] is True
    assert fields["CbteFch"] == {"name": "CbteFch", "type": "string", "required": False}
    assert find(fields["Iva"]["children"], "AlicIva")["list"] is True


def test_describe_keeps_parameters_inside_the_credentials_block(clients):
    params = describe_operation(clients["wsfex"], "FEXGetLast_CMP")["params"]
    block = find(params, "Auth")
    assert [c["name"] for c in block["children"]] == ["Pto_venta", "Cbte_Tipo"]


def test_describe_unknown_method(clients):
    with pytest.raises(KeyError, match="FECompUltimoAutorizado"):
        describe_operation(clients["wsfe"], "FENoExiste")


@pytest.mark.parametrize(
    ("service", "method", "expected"),
    [
        ("wsfe", "FECompUltimoAutorizado", {"Auth": {"Token": "TOKEN", "Sign": "SIGN", "Cuit": CUIT}}),
        ("padron_a5", "getPersona_v2", {"token": "TOKEN", "sign": "SIGN", "cuitRepresentada": CUIT}),
        (
            "wsfecred",
            "consultarObligadoRecepcion",
            {"authRequest": {"token": "TOKEN", "sign": "SIGN", "cuitRepresentada": CUIT}},
        ),
        (
            "wsfex",
            "FEXGetLast_CMP",
            {"Auth": {"Token": "TOKEN", "Sign": "SIGN", "Cuit": CUIT, "Pto_venta": 1, "Cbte_Tipo": 19}},
        ),
        (
            "miargentina",
            "ObtenerInformacionLaboral",
            {"credencial": {"Token": "TOKEN", "Sign": "SIGN", "CUITrepresentada": CUIT}},
        ),
        (
            "veconsumerws",
            "consultarComunicaciones",
            {"authRequest": {"token": "TOKEN", "sign": "SIGN", "cuitRepresentada": CUIT}},
        ),
        ("wsfe", "FEDummy", {}),
    ],
)
def test_credentials_go_where_the_wsdl_says(clients, service, method, expected):
    params = {"Auth": {"Pto_venta": 1, "Cbte_Tipo": 19}} if service == "wsfex" else {}
    payload = with_credentials(clients[service], method, params, TICKET, CUIT)
    assert {k: v for k, v in payload.items() if k in expected} == expected


def test_credentials_keep_the_parameters(clients):
    payload = with_credentials(clients["wsfe"], "FECompUltimoAutorizado", {"PtoVta": 1}, TICKET, CUIT)
    assert payload["PtoVta"] == 1


def test_every_method_with_an_effect_is_blocked(clients):
    issuing = {
        "FECAESolicitar",
        "FECAEASolicitar",
        "FECAEARegInformativo",
        "FECAEASinMovimientoInformar",
        "FEXAuthorize",
        "aceptarFECred",
        "rechazarFECred",
        "rechazarNotaDC",
        "informarCancelacionTotalFECred",
        "informarFacturaAgtDptoCltv",
        "modificarOpcionTransferencia",
        "consumirComunicacion",
    }
    # customs query services are read-only as a whole, see test_a_query_only_service_allows_every_method
    methods = {
        m["method"]: m["read_only"]
        for name, c in clients.items()
        if name != "wconsdeclaracion"
        for m in operations(c)
    }
    assert issuing <= set(methods)
    assert not any(methods[m] for m in issuing)
    assert sum(methods.values()) == len(methods) - len(issuing)


def test_call_refuses_an_issuing_method():
    sessions = SimpleNamespace(registry=load_registry())
    with pytest.raises(AccessDenied):
        generic.call(sessions, None, "sid", "wsfe", "FECAESolicitar", {})
    assert is_read_method("BFEGetPARAM_MON") and not is_read_method("BFEAuthorize")


def test_describe_hides_a_block_with_only_credentials(clients):
    params = describe_operation(clients["miargentina"], "ObtenerInformacionLaboral")["params"]
    assert params == [{"name": "cuil", "type": "long", "required": True}]


def test_a_query_only_service_allows_every_method(clients):
    assert load_registry().service("wconsdeclaracion").read_only
    methods = operations(clients["wconsdeclaracion"], read_only_service=True)
    assert all(m["read_only"] for m in methods)
    assert not is_read_method("DetalladaEstado")


def test_customs_block_keeps_agent_type_and_role(clients):
    client = clients["wconsdeclaracion"]
    block = find(describe_operation(client, "DetalladaEstado")["params"], "argWSAutenticacionEmpresa")
    assert [c["name"] for c in block["children"]] == ["TipoAgente", "Rol"]
    params = {"argWSAutenticacionEmpresa": {"TipoAgente": "IMEX", "Rol": "IMEX"}}
    payload = with_credentials(client, "DetalladaEstado", params, TICKET, CUIT)
    assert payload["argWSAutenticacionEmpresa"] == {
        "TipoAgente": "IMEX",
        "Rol": "IMEX",
        "Token": "TOKEN",
        "Sign": "SIGN",
        "CuitEmpresaConectada": CUIT,
    }
