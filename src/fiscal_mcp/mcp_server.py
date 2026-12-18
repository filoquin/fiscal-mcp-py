import base64
import json
import mimetypes
from collections.abc import Callable
from enum import StrEnum
from functools import wraps
from typing import Annotated, Any
from urllib.parse import quote

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, TextContent, ToolAnnotations
from pydantic import Field

from .auth import ClientTokenVerifier
from .core.errors import AccessDenied, FiscalWsError, SecretError, SessionError
from .core.registry import WSAA_CODE, Environment, load_registry
from .services import dfe, generic, wsfe_voucher
from .services.sessions import SessionService
from .services.status import service_status as check_service
from .services.wsfe_voucher import WsfeVoucher
from .settings import Settings
from .stores.clients import Client, JsonClientStore
from .stores.secrets import LocalFileSecretStore, SecretResolver
from .stores.sessions import SqliteSessionStore

settings = Settings()
registry = load_registry()
clients = JsonClientStore(settings.clients_file)
sessions = SessionService(
    registry,
    SqliteSessionStore(settings.sessions_db),
    SecretResolver(LocalFileSecretStore(settings.secrets_dir)),
    settings.wsdl_cache_ttl,
)

server = MCPServer(
    name="fiscal-mcp",
    instructions="Web services de ARCA. Primero se abre una sesión con `login` (ahí se fija el "
    "entorno: homologación o producción) y después se pasa su session_id a las demás tools.",
    token_verifier=ClientTokenVerifier(clients),
    auth=AuthSettings(
        issuer_url=settings.public_url,
        resource_server_url=f"{settings.public_url}/mcp",
    ),
)

# enums, so the schema lists the valid codes and the client rejects any other
ServiceCode = StrEnum("ServiceCode", {code: code for code in registry.services if code != WSAA_CODE})
SessionId = Annotated[str, Field(description="session_id que devolvió login")]
Cuit = Annotated[str, Field(pattern=r"^\d{11}$", description="CUIT de 11 dígitos, sin guiones")]

EXPECTED_ERRORS = (FiscalWsError, SessionError, SecretError, AccessDenied, ValueError, KeyError)


def current_client() -> Client:
    token = get_access_token()
    client = clients.get(token.client_id) if token else None
    if client is None:
        raise ToolError("Unknown client")
    return client


def tool_errors(func: Callable) -> Callable:
    """Expected failures reach the client with their message; anything else stays generic."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except EXPECTED_ERRORS as error:
            raise ToolError(str(error)) from error

    return wrapper


READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


@server.tool(title="Estado de un web service de ARCA", annotations=READ_ONLY)
@tool_errors
def service_status(
    service: ServiceCode,
    environment: Environment = Environment.HOMOLOGATION,
) -> dict[str, Any]:
    """Consulta si un web service de ARCA está funcionando. No pide sesión ni certificado."""
    return check_service(registry, service.value, environment, settings.wsdl_cache_ttl)


@server.tool(
    title="Abrir una sesión en ARCA",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
)
@tool_errors
def login(
    cuit: Cuit,
    services: Annotated[
        list[ServiceCode],
        Field(
            min_length=1,
            description="Servicios a usar en la sesión, por ejemplo [wsfe, ws_sr_constancia_inscripcion]",
        ),
    ],
    secret_ref: Annotated[
        str | None,
        Field(
            description="Dónde está el certificado, por ejemplo local:demo. "
            "Si el cliente tiene uno solo, se omite"
        ),
    ] = None,
    environment: Environment = Environment.HOMOLOGATION,
) -> dict[str, Any]:
    """Abre una sesión para un CUIT y pide un ticket de acceso para cada servicio.

    El entorno queda fijo para toda la sesión. Hay una sesión por CUIT y entorno: si ya existe,
    devuelve la misma y le suma los servicios pedidos. Si hay un ticket vigente del mismo
    certificado, se reusa en vez de pedir otro. Si falta secret_ref y el cliente tiene más de un certificado,
    hay que preguntarle a la persona dónde está el suyo.
    """
    return sessions.login(current_client(), cuit, environment, [s.value for s in services], secret_ref)


@server.tool(title="Estado de una sesión", annotations=READ_ONLY)
@tool_errors
def session_info(session_id: SessionId) -> dict[str, Any]:
    """CUIT, entorno y servicios de una sesión, con el vencimiento de cada ticket."""
    return sessions.info(current_client(), session_id)


@server.tool(title="Sesiones abiertas", annotations=READ_ONLY)
@tool_errors
def list_sessions(cuit: Cuit, environment: Environment = Environment.HOMOLOGATION) -> dict[str, Any]:
    """Sesiones abiertas de un CUIT en un entorno, con los servicios que tienen ticket vigente.

    Sirve para saber si ya hay conexión antes de hacer login. Solo responde por el CUIT que se
    pregunta: no lista los demás.
    """
    return {"sessions": sessions.find(current_client(), cuit, environment)}


@server.tool(
    title="Cerrar una sesión",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True),
)
@tool_errors
def logout(session_id: SessionId) -> dict[str, Any]:
    """Cierra una sesión en este server. En ARCA sus tickets siguen vigentes hasta que vencen."""
    sessions.logout(current_client(), session_id)
    return {"session_id": session_id, "closed": True}


@server.tool(title="Métodos y parámetros de un web service", annotations=READ_ONLY)
@tool_errors
def describe(
    service: ServiceCode,
    method: Annotated[
        str | None,
        Field(description="Método, por ejemplo FECompUltimoAutorizado. Sin él, lista los métodos"),
    ] = None,
    environment: Environment = Environment.HOMOLOGATION,
) -> dict[str, Any]:
    """Lo que ofrece un web service de ARCA, leído de su WSDL. No pide sesión.

    Sin method, lista los métodos e indica cuáles son de solo lectura. Con method, devuelve sus
    parámetros con el nombre, el tipo, si son obligatorios, si son listas y sus hijos. Las
    credenciales no aparecen: las completa el server.
    """
    return generic.describe(registry, service.value, method, environment, settings.wsdl_cache_ttl)


@server.tool(title="Llamar a un método de lectura de un web service", annotations=READ_ONLY)
@tool_errors
def call(
    session_id: SessionId,
    service: ServiceCode,
    method: Annotated[str, Field(description="Método del servicio, tal como lo lista describe")],
    params: Annotated[
        dict[str, Any] | None,
        Field(description="Parámetros con los nombres del WSDL, sin credenciales. Ver describe"),
    ] = None,
) -> dict[str, Any]:
    """Llama a un método de solo lectura de un web service de ARCA y devuelve su respuesta tal cual.

    Los nombres y la estructura de params son los del WSDL: consultarlos antes con describe. Las
    credenciales las agrega el server. Los errores de ARCA vienen dentro de la respuesta. Los
    métodos con efecto en ARCA (pedir CAE, autorizar, abrir una comunicación) no se pueden llamar así.
    Pide una sesión con el servicio.
    """
    return generic.call(sessions, current_client(), session_id, service.value, method, params)


@server.tool(title="WSFE: armar un comprobante sin enviarlo", annotations=READ_ONLY)
@tool_errors
def wsfe_build_voucher(session_id: SessionId, voucher: WsfeVoucher) -> dict[str, Any]:
    """Arma el pedido de CAE de un comprobante y lo devuelve sin mandarlo a ARCA, para revisarlo.

    Si no se da el número, consulta el último autorizado y usa el siguiente. Pide una sesión con wsfe.
    """
    return wsfe_voucher.build_voucher(sessions, current_client(), session_id, voucher)


@server.tool(
    title="WSFE: pedir el CAE de un comprobante",
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
    ),
)
@tool_errors
def wsfe_authorize_voucher(session_id: SessionId, voucher: WsfeVoucher) -> dict[str, Any]:
    """Pide a ARCA el CAE de un comprobante (factura, nota de débito o de crédito) sin detalle.

    Un comprobante autorizado no se puede anular: se corrige con una nota de crédito. En producción
    tiene efecto fiscal. Conviene revisarlo antes con wsfe_build_voucher. El server solo controla la
    forma de los datos: qué comprobante corresponde y si los importes cierran lo decide quien
    factura, y ARCA rechaza lo que no cumple. Si no se da el número, se
    usa el último autorizado + 1. Devuelve el resultado (A aprobado, R rechazado), el CAE, su
    vencimiento y las observaciones de ARCA. Pide una sesión con wsfe.
    """
    return wsfe_voucher.authorize_voucher(sessions, current_client(), session_id, voucher)


@server.tool(
    title="Domicilio Fiscal Electrónico: abrir una comunicación",
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True
    ),
)
@tool_errors
def dfe_open_communication(
    session_id: SessionId,
    communication_id: Annotated[int, Field(description="idComunicacion que da consultarComunicaciones")],
    include_attachments: Annotated[
        bool, Field(description="Traer también los archivos adjuntos. Pueden ser pesados")
    ] = False,
) -> CallToolResult:
    """Abre una comunicación del Domicilio Fiscal Electrónico y devuelve su mensaje completo.

    ARCA la registra como leída y no se puede deshacer. Si es una notificación, abrirla la da por
    notificada ese día (RG 4280, art. 7) y empiezan a correr los plazos: hay que pedir confirmación
    a la persona antes, una por una. Para listarlas sin abrirlas (asunto, fecha, estado) está `call`
    con consultarComunicaciones. Pide una sesión con veconsumerws.
    """
    communication, files = dfe.open_communication(
        sessions, current_client(), session_id, communication_id, include_attachments
    )
    attachments = [
        EmbeddedResource(
            type="resource",
            resource=BlobResourceContents(
                uri=f"dfe://{communication_id}/{number}/{quote(file.filename, safe='')}",
                mime_type=mimetypes.guess_type(file.filename)[0] or "application/octet-stream",
                blob=base64.b64encode(file.content).decode("ascii"),
            ),
        )
        for number, file in enumerate(files, 1)
    ]
    text = json.dumps(communication, ensure_ascii=False, indent=2, default=str)
    return CallToolResult(content=[TextContent(type="text", text=text), *attachments])


def run() -> None:
    server.run("streamable-http", host=settings.host, port=settings.port)
