# fiscal-mcp

Servidor MCP y CLI para los web services de ARCA (ex AFIP): autenticación WSAA, padrón, factura electrónica (WSFEv1, WSFEX, WSBFE), factura de crédito (WSFECRED) y Domicilio Fiscal Electrónico (WSCCOMU).

Estado: en desarrollo.

Es una herramienta transparente sobre [zeep](https://docs.python-zeep.org/): el contrato de cada servicio es su WSDL. El server agrega lo que el WSDL no resuelve: el login en WSAA, las sesiones por CUIT y entorno, las credenciales en cada llamada y la emisión de comprobantes con sus cálculos.

## Uso

Requiere [uv](https://docs.astral.sh/uv/).

```
uv run fiscal-mcp services            # servicios de ARCA
uv run fiscal-mcp status wsfe         # estado de un servicio (homologación)
uv run fiscal-mcp status wsfe --env production
uv run fiscal-mcp serve               # server MCP en http://127.0.0.1:8000/mcp
```

Configuración por variables de entorno:

| Variable | Por defecto |
|---|---|
| `FISCAL_MCP_DATA_DIR` | `~/.local/share/fiscal-mcp` |
| `FISCAL_MCP_HOST` | `127.0.0.1` |
| `FISCAL_MCP_PORT` | `8000` |
| `FISCAL_MCP_WSDL_CACHE_TTL` | `86400` (segundos): cada cuánto se vuelve a bajar el WSDL de un servicio |

## Tools MCP

| Tool | Qué hace |
|---|---|
| `login`, `list_sessions`, `session_info`, `logout` | sesión por CUIT y entorno, con un ticket de WSAA por servicio |
| `service_status` | consulta el método dummy de un servicio; no pide sesión ni certificado |
| `describe` | métodos de un servicio y parámetros de uno de ellos, leídos del WSDL |
| `call` | llama a un método **de lectura** con las credenciales de la sesión y devuelve la respuesta de ARCA tal cual |
| `wsfe_build_voucher` | arma el pedido de CAE de un comprobante sin mandarlo |
| `wsfe_authorize_voucher` | pide el CAE: número siguiente, IVA y totales calculados |
| `dfe_open_communication` | abre una comunicación del Domicilio Fiscal Electrónico, con sus adjuntos. **Queda leída y, si es una notificación, notificada** |

`call` no llama a métodos con efecto en ARCA (pedir CAE, autorizar, aceptar o rechazar una FCE, abrir una comunicación): eso va por su propia tool, si la hay.

## Ejemplos

[docs/ejemplos-de-uso.md](docs/ejemplos-de-uso.md): qué se le pide al asistente y qué hace con las tools, desde conectarse hasta facturar, anular y consultar.

## Skill

[skills/facturar-arca/SKILL.md](skills/facturar-arca/SKILL.md) guía al modelo para emitir y consultar comprobantes con estas tools: conexión, qué comprobante corresponde, cómo armar los importes, confirmación antes de autorizar y consulta de a un comprobante. [ejemplos.md](skills/facturar-arca/ejemplos.md) tiene cada llamada con la respuesta real de homologación. Se instala copiando la carpeta en `.claude/skills/` (Claude Code) o en el lugar de skills de cada cliente.

## Desarrollo

```
uv run ruff check src tests
uv run pytest              # sin red
uv run pytest -m live      # contra los servicios de homologación de ARCA
```

Las URLs de los servicios y los tipos de comprobante están en [`src/fiscal_mcp/contract/`](src/fiscal_mcp/contract/README.md). Los WSDL de homologación para los tests sin red, en `tests/fixtures/wsdl/`.

## Licencia

AGPL-3.0-or-later.
