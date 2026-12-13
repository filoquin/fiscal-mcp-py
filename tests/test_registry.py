import pytest

from fiscal_mcp.core.registry import Environment, load_registry


def test_services_load():
    registry = load_registry()
    assert {"LoginCms", "ws_sr_padron_a5", "wsfe", "miargentina-ws"} <= set(registry.services)


def test_url_depends_on_environment():
    wsfe = load_registry().service("wsfe")
    assert "wswhomo" in wsfe.url(Environment.HOMOLOGATION)
    assert "servicios1" in wsfe.url(Environment.PRODUCTION)


def test_unknown_service():
    with pytest.raises(KeyError, match="Unknown service"):
        load_registry().service("nope")


def test_document_types_load():
    factura_a = load_registry().document_type(1)
    assert (factura_a.letter, factura_a.kind) == ("A", "invoice")
