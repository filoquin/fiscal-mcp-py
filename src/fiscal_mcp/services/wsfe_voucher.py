"""Electronic invoice without detail (WSFEv1): build the CAE request and send it.

The input is the voucher as the issuer decides it, with amounts already computed.
Only its shape is checked here: which voucher to issue, and whether its amounts
make sense, is business logic that belongs to the guide (skill), and ARCA has the
last word. The request follows the FECAESolicitar types of the WSDL.
"""

import threading
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from ..core.errors import FiscalWsError, to_plain
from ..core.registry import DocumentType
from ..stores.clients import Client
from .sessions import SessionService

SERVICE = "wsfe"
CENT = Decimal("0.01")
FCE_INVOICE_CODES = (201, 206, 211)
FCE_CREDIT_DEBIT_CODES = (202, 203, 207, 208, 212, 213)
# percentage of each VAT rate id, from FEParamGetTiposIva
VAT_RATES = {
    3: Decimal(0),
    4: Decimal("10.5"),
    5: Decimal(21),
    6: Decimal(27),
    8: Decimal(5),
    9: Decimal("2.5"),
}


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


class Receiver(BaseModel):
    doc_type: int = Field(description="Tipo de documento: 80 CUIT, 86 CUIL, 96 DNI, 99 sin identificar")
    doc_number: str = Field(
        pattern=r"^\d+$", description="Número de documento, sin guiones; 0 si doc_type es 99"
    )
    vat_condition: int = Field(
        description="Condición frente al IVA (FEParamGetCondicionIvaReceptor): "
        "1 responsable inscripto, 4 exento, 5 consumidor final, 6 monotributo…"
    )


class VatItem(BaseModel):
    """VAT of one rate. Give the net (base) or the amount with VAT included (gross); the rest is computed."""

    rate_id: int = Field(description="Alícuota (FEParamGetTiposIva): 3 = 0%, 4 = 10,5%, 5 = 21%…")
    base: Decimal | None = Field(default=None, description="Neto gravado de esa alícuota, sin IVA")
    gross: Decimal | None = Field(
        default=None, description="Importe con IVA incluido de esa alícuota, en lugar de base"
    )
    amount: Decimal | None = Field(
        default=None, description="IVA de esa alícuota; si falta, base × alícuota (o gross − base)"
    )

    @model_validator(mode="after")
    def compute(self) -> "VatItem":
        if (self.base is None) == (self.gross is None):
            raise ValueError("give either base (without VAT) or gross (with VAT included)")
        if self.gross is not None and self.amount is not None:
            raise ValueError("with gross the VAT is computed: leave amount out")
        if self.amount is None:
            rate = VAT_RATES.get(self.rate_id)
            if rate is None:
                raise ValueError(f"unknown VAT rate {self.rate_id}: give base and amount")
            if self.gross is not None:
                # the total stays as given; the VAT differs from base × rate by less than a cent
                self.base = cents(self.gross * 100 / (100 + rate))
                self.amount = cents(self.gross) - self.base
            else:
                self.amount = cents(self.base * rate / 100)
        return self


class Tribute(BaseModel):
    tribute_id: int = Field(description="Tipo de tributo (FEParamGetTiposTributos)")
    base: Decimal
    rate: Decimal = Field(description="Alícuota en porcentaje")
    amount: Decimal


class RelatedVoucher(BaseModel):
    voucher_type: int
    pos: int
    number: int
    cuit: str | None = Field(default=None, pattern=r"^\d{11}$", description="Por defecto, el CUIT del emisor")
    voucher_date: date | None = None


class Optional_(BaseModel):
    id: str = Field(description="Código ARCA del dato opcional")
    value: str


class WsfeVoucher(BaseModel):
    """A voucher for WSFEv1, with its amounts already computed."""

    pos: int = Field(ge=1, description="Punto de venta")
    voucher_type: int = Field(ge=1, description="Tipo de comprobante (FEParamGetTiposCbte)")
    concept: Literal[1, 2, 3] = Field(description="1 productos, 2 servicios, 3 productos y servicios")
    receiver: Receiver
    number: int | None = Field(
        default=None, ge=1, description="Número; si falta, el server usa el último + 1"
    )
    issue_date: date | None = Field(default=None, description="Fecha del comprobante; por defecto, hoy")
    vat: list[VatItem] = Field(default_factory=list, description="IVA por alícuota")
    net: Decimal | None = Field(
        default=None, description="Importe neto. Si falta, la suma de las bases del IVA (en una C, el neto)"
    )
    untaxed: Decimal = Field(default=Decimal(0), description="Importe no gravado")
    exempt: Decimal = Field(default=Decimal(0), description="Importe exento")
    tributes: list[Tribute] = Field(default_factory=list)
    currency: str = Field(default="PES", description="Código ARCA de la moneda (FEParamGetTiposMonedas)")
    currency_rate: Decimal = Field(default=Decimal(1), gt=0)
    same_currency_payment: bool = Field(default=False, description="Se cancela en la misma moneda extranjera")
    service_from: date | None = Field(default=None, description="Servicios: inicio del período")
    service_to: date | None = Field(default=None, description="Servicios: fin del período")
    payment_due: date | None = Field(
        default=None,
        description="Servicios y FCE: vencimiento del pago; por defecto, la fecha del comprobante",
    )
    related: list[RelatedVoucher] = Field(default_factory=list, description="NC/ND: comprobantes asociados")
    period_from: date | None = Field(default=None, description="NC/ND sin asociados: inicio del período")
    period_to: date | None = Field(default=None, description="NC/ND sin asociados: fin del período")
    fce_transmission: Literal["SCA", "ADC"] | None = Field(
        default=None, description="FCE: transmisión, SCA (circulación abierta) o ADC (agente de depósito)"
    )
    cbu: str | None = Field(default=None, pattern=r"^\d{22}$", description="FCE: CBU del emisor")
    fce_cancellation: bool | None = Field(default=None, description="NC/ND FCE: si anula la factura")
    optionals: list[Optional_] = Field(default_factory=list, description="Otros datos opcionales de ARCA")


def totals(voucher: WsfeVoucher) -> dict[str, Decimal]:
    taxable = cents(sum((i.base for i in voucher.vat), Decimal(0)))
    vat = cents(sum((i.amount for i in voucher.vat), Decimal(0)))
    tributes = cents(sum((t.amount for t in voucher.tributes), Decimal(0)))
    net = cents(voucher.net) if voucher.net is not None else taxable
    untaxed, exempt = cents(voucher.untaxed), cents(voucher.exempt)
    return {
        "net": net,
        "vat": vat,
        "untaxed": untaxed,
        "exempt": exempt,
        "tributes": tributes,
        "total": net + vat + untaxed + exempt + tributes,
    }


def optionals(voucher: WsfeVoucher) -> list[dict[str, Any]]:
    """The optionals given, plus those of the MiPyME documents."""
    values: list[dict[str, Any]] = [{"Id": o.id, "Valor": o.value} for o in voucher.optionals]
    given = {o.id for o in voucher.optionals}

    def add(code: str, value: str | None) -> None:
        if value is not None and code not in given:
            values.append({"Id": code, "Valor": value})

    if voucher.voucher_type in FCE_INVOICE_CODES:
        add("27", voucher.fce_transmission)
        add("2101", voucher.cbu)
    if voucher.voucher_type in FCE_CREDIT_DEBIT_CODES and voucher.fce_cancellation is not None:
        add("22", "S" if voucher.fce_cancellation else "N")
    return values


def _amount(value: Decimal) -> str:
    return f"{value:.2f}"


def _day(value: date) -> str:
    return value.strftime("%Y%m%d")


def cae_request(
    voucher: WsfeVoucher,
    number: int,
    today: date,
    document_type: DocumentType | None,
    issuer_cuit: str,
) -> dict[str, Any]:
    """The FeCAEReq parameter of FECAESolicitar, for one voucher."""
    amounts = totals(voucher)
    issue_date = voucher.issue_date or today
    foreign = voucher.currency != "PES"
    same_currency = "S" if foreign and voucher.same_currency_payment else "N"
    kind = document_type.kind if document_type else None

    detail: dict[str, Any] = {
        "Concepto": voucher.concept,
        "DocTipo": voucher.receiver.doc_type,
        "DocNro": int(voucher.receiver.doc_number),
        "CbteDesde": number,
        "CbteHasta": number,
        "CbteFch": _day(issue_date),
        "ImpTotal": _amount(amounts["total"]),
        "ImpTotConc": _amount(amounts["untaxed"]),
        "ImpNeto": _amount(amounts["net"]),
        "ImpOpEx": _amount(amounts["exempt"]),
        "ImpTrib": _amount(amounts["tributes"]),
        "ImpIVA": _amount(amounts["vat"]),
    }
    if voucher.concept != 1:
        if voucher.service_from:
            detail["FchServDesde"] = _day(voucher.service_from)
        if voucher.service_to:
            detail["FchServHasta"] = _day(voucher.service_to)
    # the payment due date is only asked for services and for MiPyME invoices
    if voucher.concept != 1 or voucher.voucher_type in FCE_INVOICE_CODES:
        detail["FchVtoPago"] = _day(voucher.payment_due or issue_date)
    detail["MonId"] = voucher.currency
    # paid in the same foreign currency with a future date: ARCA sets the rate itself
    if not (same_currency == "S" and issue_date > today):
        detail["MonCotiz"] = f"{voucher.currency_rate:.6f}"
    if foreign:
        detail["CanMisMonExt"] = same_currency
    detail["CondicionIVAReceptorId"] = voucher.receiver.vat_condition
    if voucher.vat:
        detail["Iva"] = {
            "AlicIva": [
                {"Id": i.rate_id, "BaseImp": _amount(i.base), "Importe": _amount(i.amount)}
                for i in voucher.vat
            ]
        }
    if voucher.tributes:
        detail["Tributos"] = {
            "Tributo": [
                {
                    "Id": t.tribute_id,
                    "BaseImp": _amount(t.base),
                    "Alic": _amount(t.rate),
                    "Importe": _amount(t.amount),
                }
                for t in voucher.tributes
            ]
        }
    if voucher.related:
        related = []
        for r in voucher.related:
            item: dict[str, Any] = {
                "Tipo": r.voucher_type,
                "PtoVta": r.pos,
                "Nro": r.number,
                "Cuit": r.cuit or issuer_cuit,
            }
            if r.voucher_date:
                item["CbteFch"] = _day(r.voucher_date)
            related.append(item)
        detail["CbtesAsoc"] = {"CbteAsoc": related}
    extra_optionals = optionals(voucher)
    if extra_optionals:
        detail["Opcionales"] = {"Opcional": extra_optionals}
    if (
        kind in ("credit_note", "debit_note")
        and voucher.period_from
        and voucher.period_to
        and not voucher.related
    ):
        detail["PeriodoAsoc"] = {"FchDesde": _day(voucher.period_from), "FchHasta": _day(voucher.period_to)}

    return {
        "FeCabReq": {"CantReg": 1, "PtoVta": voucher.pos, "CbteTipo": voucher.voucher_type},
        "FeDetReq": {"FECAEDetRequest": [detail]},
    }


# one numbering at a time per CUIT, point of sale, type and environment
_number_locks: defaultdict[tuple, threading.Lock] = defaultdict(threading.Lock)
_number_locks_guard = threading.Lock()


def _number_lock(*key: Any) -> threading.Lock:
    with _number_locks_guard:
        return _number_locks[key]


def _raise_errors(answer: dict[str, Any]) -> None:
    errors = _messages(answer, "Errors", "Err")
    if errors:
        raise FiscalWsError("; ".join(f"{e['code']}: {e['message']}" for e in errors))


def _last_number(sessions: SessionService, client: Client, session_id: str, voucher: WsfeVoucher) -> int:
    params = {"PtoVta": voucher.pos, "CbteTipo": voucher.voucher_type}
    result = sessions.call_method(client, session_id, SERVICE, "FECompUltimoAutorizado", params)
    answer = to_plain(result.response) or {}
    _raise_errors(answer)
    return answer.get("CbteNro") or 0


def _prepare(
    sessions: SessionService, client: Client, session_id: str, voucher: WsfeVoucher
) -> tuple[dict[str, Any], int]:
    session = sessions.get(client, session_id)
    number = voucher.number or _last_number(sessions, client, session_id, voucher) + 1
    document_type = sessions.registry.document_type(voucher.voucher_type)
    return {"FeCAEReq": cae_request(voucher, number, date.today(), document_type, session.cuit)}, number


def _plain_totals(voucher: WsfeVoucher) -> dict[str, str]:
    return {key: str(value) for key, value in totals(voucher).items()}


def build_voucher(
    sessions: SessionService, client: Client, session_id: str, voucher: WsfeVoucher
) -> dict[str, Any]:
    """The request that would be sent, without sending it."""
    payload, number = _prepare(sessions, client, session_id, voucher)
    document_type = sessions.registry.document_type(voucher.voucher_type)
    return {
        "number": number,
        "document_type": document_type.name if document_type else None,
        "totals": _plain_totals(voucher),
        "vat": [{"rate_id": i.rate_id, "base": str(i.base), "amount": str(i.amount)} for i in voucher.vat],
        "payload": payload,
    }


def _messages(node: Any, *path: str) -> list[dict[str, Any]]:
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    items = node if isinstance(node, list) else [node] if node else []
    return [{"code": item.get("Code"), "message": item.get("Msg")} for item in items if item]


def authorize_voucher(
    sessions: SessionService, client: Client, session_id: str, voucher: WsfeVoucher
) -> dict[str, Any]:
    """Ask ARCA for the CAE of a voucher."""
    session = sessions.get(client, session_id)
    with _number_lock(session.cuit, session.environment, voucher.pos, voucher.voucher_type):
        payload, number = _prepare(sessions, client, session_id, voucher)
        result = sessions.call_method(client, session_id, SERVICE, "FECAESolicitar", payload)
        answer = to_plain(result.response) or {}

    errors = _messages(answer, "Errors", "Err")
    details = ((answer.get("FeDetResp") or {}).get("FECAEDetResponse")) or []
    if not details:
        raise FiscalWsError(
            "; ".join(f"{e['code']}: {e['message']}" for e in errors) or "Empty answer from ARCA"
        )
    detail = details[0]
    result = detail.get("Resultado")
    due = detail.get("CAEFchVto")
    return {
        "approved": result == "A",
        "result": result,
        "cae": detail.get("CAE") or None,
        "cae_due": datetime.strptime(due, "%Y%m%d").date().isoformat() if due else None,
        "pos": voucher.pos,
        "voucher_type": voucher.voucher_type,
        "number": number,
        "totals": _plain_totals(voucher),
        "observations": _messages(detail, "Observaciones", "Obs"),
        "errors": errors,
        "events": _messages(answer, "Events", "Evt"),
    }
