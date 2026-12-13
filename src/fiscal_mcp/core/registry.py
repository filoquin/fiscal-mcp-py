"""Services of ARCA and voucher types, loaded from the package data."""

from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from importlib.resources import files
from typing import Any

import yaml

WSAA_CODE = "LoginCms"


class Environment(StrEnum):
    HOMOLOGATION = "homologation"
    PRODUCTION = "production"


@dataclass(frozen=True)
class Service:
    code: str
    name: str
    urls: dict[Environment, str]
    # a query-only service: every method may be called, whatever its name
    read_only: bool = False

    def url(self, environment: Environment) -> str:
        return self.urls[environment]


@dataclass(frozen=True)
class DocumentType:
    """A voucher type of ARCA, with its letter and kind."""

    code: int
    name: str
    letter: str | None = None
    kind: str | None = None  # invoice, debit_note or credit_note


@dataclass(frozen=True)
class Registry:
    services: dict[str, Service]
    document_types: dict[int, DocumentType] = field(default_factory=dict)

    def document_type(self, code: int) -> DocumentType | None:
        return self.document_types.get(code)

    def service(self, code: str) -> Service:
        try:
            return self.services[code]
        except KeyError:
            raise KeyError(f"Unknown service '{code}'") from None


def _read(name: str) -> dict[str, Any]:
    return yaml.safe_load(files("fiscal_mcp.contract").joinpath(name).read_text())


@cache
def load_registry() -> Registry:
    services = {
        item["code"]: Service(
            code=item["code"],
            name=item["name"],
            urls={Environment(env): url for env, url in item["urls"].items()},
            read_only=item.get("read_only", False),
        )
        for item in _read("services.yaml")["services"]
    }
    document_types = {
        item["code"]: DocumentType(
            code=item["code"], name=item["name"], letter=item.get("letter"), kind=item.get("kind")
        )
        for item in _read("document_types.yaml")["document_types"]
    }
    return Registry(services=services, document_types=document_types)
