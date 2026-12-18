"""SOAP access to the ARCA services, with the trace of each call."""

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from lxml import etree
from requests.adapters import HTTPAdapter
from urllib3.util.ssl_ import create_urllib3_context
from zeep import Client, Settings, Transport
from zeep.wsdl import Document

from .errors import FiscalWsError

_logger = logging.getLogger(__name__)

# Some *.afip.gov.ar servers use a DH key too small for the default cipher list
ARCA_CIPHERS = "DEFAULT:!DH"
TIMEOUT = 60
WSDL_TTL = 24 * 60 * 60
WSDL_RETRY = 5 * 60
# veconsumerws answers with the elements in another order than its own wsdl
ZEEP_SETTINGS = Settings(xsd_ignore_sequence_order=True)

# parsed wsdl and its expiry per url, shared by every call: it barely changes and fetching it is slow
_documents: dict[str, tuple[Document, float]] = {}
_document_locks: dict[str, threading.Lock] = {}


class FiscalHTTPAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = create_urllib3_context(ciphers=ARCA_CIPHERS)
        return super().init_poolmanager(*args, **kwargs)


class FiscalTransport(Transport):
    """Transport that keeps the sent and received envelopes of its own calls.

    One transport per client, so the trace belongs to this call only.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.session.mount("https://", FiscalHTTPAdapter())
        self.xml_request: str | None = None
        self.xml_response: str | None = None

    def post(self, address, message, headers):
        try:
            response = super().post(address, message, headers)
        finally:
            self.xml_request = self._pretty(message)
        self.xml_response = self._pretty(response.content)
        return response

    @staticmethod
    def _pretty(content) -> str | None:
        try:
            return etree.tostring(etree.fromstring(content), pretty_print=True).decode("utf-8")
        except Exception:
            return None


@dataclass
class CallResult:
    response: Any
    xml_request: str | None
    xml_response: str | None


def _document(url: str, ttl: int) -> Document:
    """Parsed wsdl of a url, downloaded again only after ttl seconds (0: every time)."""
    with _document_locks.setdefault(url, threading.Lock()):
        cached = _documents.get(url)
        now = time.monotonic()
        if cached and ttl > 0 and now < cached[1]:
            return cached[0]
        try:
            document = Document(
                url,
                FiscalTransport(operation_timeout=TIMEOUT, timeout=TIMEOUT),
                settings=ZEEP_SETTINGS,
            )
        except Exception as error:
            if cached:
                # ARCA is down or slow: the expired wsdl still describes the service
                _logger.warning("Could not refresh the wsdl of %s, keeping the cached one: %s", url, error)
                _documents[url] = (cached[0], now + WSDL_RETRY)
                return cached[0]
            raise FiscalWsError(f"Could not connect to {url}: {error}") from error
        _documents[url] = (document, now + ttl)
        return document


def build_client(url: str, wsdl_cache_ttl: int = WSDL_TTL) -> tuple[Client, FiscalTransport]:
    """zeep client for a service url, over the cached wsdl, with the trace of its own calls."""
    document = _document(url, wsdl_cache_ttl)
    transport = FiscalTransport(operation_timeout=TIMEOUT, timeout=TIMEOUT)
    return Client(document, transport=transport), transport


def call_service(client: Client, transport: FiscalTransport, method: str, payload: dict) -> CallResult:
    """Call a method and return its answer along with the exchanged xml."""
    _logger.info("Calling %s", method)
    try:
        response = client.service[method](**payload)
    except Exception as error:
        raise FiscalWsError(str(error)) from error
    return CallResult(response, transport.xml_request, transport.xml_response)
