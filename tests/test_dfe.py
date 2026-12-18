"""Domicilio Fiscal Electrónico, with answers shaped as ARCA sends them (MTOM multipart)."""

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from requests import Response

from fiscal_mcp import mcp_server
from fiscal_mcp.core import transport
from fiscal_mcp.core.errors import AccessDenied, FiscalWsError, to_plain
from fiscal_mcp.core.registry import load_registry
from fiscal_mcp.services import dfe, generic

WSDL = str(Path(__file__).parent / "fixtures" / "wsdl" / "veconsumerws.wsdl")
NS = "http://ve.tecno.afip.gov.ar/domain/service/ws"
PDF = b"%PDF-1.4\r\n\x00\xff binary"

COMMUNICATION = f"""<r:consumirComunicacionResponse xmlns:r="{NS}"><r:Comunicacion xmlns:t="{NS}/types">
<idComunicacion>7</idComunicacion><cuitDestinatario>20111111112</cuitDestinatario>
<fechaPublicacion>2026-12-17 00:00:00</fechaPublicacion><sistemaPublicador>19</sistemaPublicador>
<sistemaPublicadorDesc>Fiscalización</sistemaPublicadorDesc><estado>1</estado>
<estadoDesc>Comunicacion No Leida</estadoDesc><asunto>Intimación</asunto><prioridad>1</prioridad>
<tieneAdjunto>true</tieneAdjunto><mensaje>Texto completo</mensaje><tiempoDeVida>0</tiempoDeVida>
<t:adjuntos>%s</t:adjuntos></r:Comunicacion></r:consumirComunicacionResponse>"""
ATTACHMENT = (
    "<t:adjunto><filename>acta 1.pdf</filename>"
    '<content><xop:Include xmlns:xop="http://www.w3.org/2004/08/xop/include" href="cid:a1@arca"/></content>'
    f"<compressed>false</compressed><contentSize>{len(PDF)}</contentSize></t:adjunto>"
)
FAULT = """<soap:Fault><soap:Code><soap:Value>soap:Receiver</soap:Value></soap:Code>
<soap:Reason><soap:Text xml:lang="en">Error 104: La Comunicación [7] no existe</soap:Text></soap:Reason>
</soap:Fault>"""


def multipart(body: str, attachment: bytes | None = None, status: int = 200) -> Response:
    envelope = (
        '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope">'
        f"<soap:Body>{body}</soap:Body></soap:Envelope>"
    )
    content = (
        b'--b\r\nContent-Type: application/xop+xml; charset=UTF-8; type="application/soap+xml"\r\n'
        b"Content-ID: <root>\r\n\r\n" + envelope.encode()
    )
    if attachment is not None:
        content += b"\r\n--b\r\nContent-Type: application/octet-stream\r\nContent-ID: <a1@arca>\r\n\r\n"
        content += attachment
    response = Response()
    response.status_code = status
    response._content = content + b"\r\n--b--\r\n"
    response.headers["Content-Type"] = 'multipart/related; type="application/xop+xml"; boundary="b"'
    return response


@pytest.fixture
def arca(monkeypatch):
    """A session against the real WSDL, with the answer of ARCA and the sent payload at hand."""
    state = SimpleNamespace(response=None, sent=None)

    def post(self, address, message, headers):
        if isinstance(state.response, Exception):
            raise state.response
        return state.response

    def call_method(client, session_id, service, method, params):
        state.sent = (service, method, params)
        soap_client, soap_transport = transport.build_client(WSDL)
        auth = {"token": "T", "sign": "S", "cuitRepresentada": 20111111112}
        payload = {**params, "authRequest": auth} if method != "dummy" else {}
        return transport.call_service(soap_client, soap_transport, method, payload)

    monkeypatch.setattr(transport.Transport, "post", post)
    state.sessions = SimpleNamespace(call_method=call_method, registry=load_registry())
    return state


def test_an_answer_in_another_order_than_the_wsdl_is_read(arca):
    arca.response = multipart(
        f'<r:dummyResponse xmlns:r="{NS}"><r:DummyResult><appserver>OK</appserver>'
        "<dbserver>OK</dbserver><authserver>OK</authserver></r:DummyResult></r:dummyResponse>"
    )
    result = arca.sessions.call_method(None, "sid", "veconsumerws", "dummy", {})
    assert to_plain(result.response) == {"dbserver": "OK", "appserver": "OK", "authserver": "OK"}


def test_open_without_attachments(arca):
    arca.response = multipart(COMMUNICATION % "")
    communication, files = dfe.open_communication(arca.sessions, None, "sid", 7)
    assert arca.sent == (
        "veconsumerws",
        "consumirComunicacion",
        {"idComunicacion": 7, "incluirAdjuntos": False},
    )
    assert communication["mensaje"] == "Texto completo"
    assert files == []


def test_open_with_attachments_gives_the_files_apart(arca):
    arca.response = multipart(COMMUNICATION % ATTACHMENT, PDF)
    communication, files = dfe.open_communication(arca.sessions, None, "sid", 7, True)
    assert files == [dfe.Attachment("acta 1.pdf", PDF)]
    (item,) = communication["adjuntos"]["adjunto"]
    assert item["filename"] == "acta 1.pdf" and "content" not in item


def test_an_error_of_arca_comes_as_it_is(arca):
    arca.response = multipart(FAULT, status=500)
    with pytest.raises(FiscalWsError) as error:
        dfe.open_communication(arca.sessions, None, "sid", 7)
    assert str(error.value) == "Error 104: La Comunicación [7] no existe"


def test_without_an_answer_it_tells_the_reading_may_be_recorded(arca):
    arca.response = ConnectionError("timeout")
    with pytest.raises(FiscalWsError, match="may have recorded"):
        dfe.open_communication(arca.sessions, None, "sid", 7)


def test_the_generic_call_does_not_open(arca):
    with pytest.raises(AccessDenied):
        generic.call(
            arca.sessions, None, "sid", "veconsumerws", "consumirComunicacion", {"idComunicacion": 7}
        )
    assert arca.sent is None


def test_the_tool_returns_the_files_as_embedded_resources(arca, monkeypatch):
    arca.response = multipart(COMMUNICATION % ATTACHMENT, PDF)
    monkeypatch.setattr(mcp_server, "sessions", arca.sessions)
    monkeypatch.setattr(mcp_server, "current_client", lambda: None)
    text, file = mcp_server.dfe_open_communication("sid", 7, True).content
    assert json.loads(text.text)["asunto"] == "Intimación"
    assert file.resource.mime_type == "application/pdf"
    assert str(file.resource.uri) == "dfe://7/1/acta%201.pdf"
    assert base64.b64decode(file.resource.blob) == PDF
