"""Domicilio Fiscal Electrónico: open a communication.

Listing is a plain read and goes through the generic call. Opening is not: ARCA
records it as read, and that makes a notification legally effective (RG 4280,
art. 7), so it has its own function.
"""

from dataclasses import dataclass
from typing import Any

from zeep.exceptions import Fault

from ..core.errors import FiscalWsError, to_plain
from ..stores.clients import Client
from .sessions import SessionService

SERVICE = "veconsumerws"


@dataclass(frozen=True)
class Attachment:
    filename: str
    content: bytes


def open_communication(
    sessions: SessionService,
    client: Client,
    session_id: str,
    communication_id: int,
    include_attachments: bool = False,
) -> tuple[dict[str, Any], list[Attachment]]:
    """The communication as ARCA sends it, and apart the files it brings."""
    params = {"idComunicacion": communication_id, "incluirAdjuntos": include_attachments}
    try:
        result = sessions.call_method(client, session_id, SERVICE, "consumirComunicacion", params)
    except FiscalWsError as error:
        if isinstance(error.__cause__, Fault):
            raise
        # no answer, or one that could not be read: the reading may be recorded all the same
        raise FiscalWsError(
            f"{error}. ARCA may have recorded the communication {communication_id} as read: "
            "check its estado with consultarComunicaciones"
        ) from error
    communication = to_plain(result.response) or {}
    files = []
    for item in (communication.get("adjuntos") or {}).get("adjunto") or []:
        content = item.pop("content", None)
        if content is not None:
            files.append(Attachment(item["filename"], content))
    return communication, files
