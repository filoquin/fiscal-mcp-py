from pathlib import Path

import pytest

from fiscal_mcp.core import transport
from fiscal_mcp.core.errors import FiscalWsError

WSDL = str(Path(__file__).parent / "fixtures" / "wsdl" / "wsfe.wsdl")


@pytest.fixture(autouse=True)
def empty_cache(monkeypatch):
    monkeypatch.setattr(transport, "_documents", {})


def test_the_parsed_wsdl_is_shared_and_each_client_has_its_own_trace():
    first, first_transport = transport.build_client(WSDL)
    second, second_transport = transport.build_client(WSDL)
    assert first.wsdl is second.wsdl
    assert first_transport is not second_transport


def test_without_ttl_the_wsdl_is_read_again():
    first, _ = transport.build_client(WSDL, 0)
    second, _ = transport.build_client(WSDL, 0)
    assert first.wsdl is not second.wsdl


def test_an_expired_wsdl_is_kept_when_arca_does_not_answer(monkeypatch):
    cached, _ = transport.build_client(WSDL)
    transport._documents[WSDL] = (cached.wsdl, 0.0)

    def down(*args, **kwargs):
        raise ConnectionError("timeout")

    monkeypatch.setattr(transport, "Document", down)
    client, _ = transport.build_client(WSDL)
    assert client.wsdl is cached.wsdl
    # it does not try again on every call
    assert transport._documents[WSDL][1] > 0.0


def test_no_wsdl_at_all_is_an_error(monkeypatch):
    def down(*args, **kwargs):
        raise ConnectionError("timeout")

    monkeypatch.setattr(transport, "Document", down)
    with pytest.raises(FiscalWsError, match="Could not connect"):
        transport.build_client(WSDL)
