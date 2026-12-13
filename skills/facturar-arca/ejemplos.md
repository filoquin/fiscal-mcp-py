# Ejemplos de facturar-arca

Llamadas reales contra homologación con el CUIT 30111111118, recortadas a lo que importa. Los números de comprobante cambian: son los de ese día.

## Conexión

¿Hay una sesión abierta?

```
list_sessions(cuit="30111111118", environment="homologation")
→ {"sessions": [{"session_id": "XYXih2hN7Ij2TAqU8Ze0rw", "cuit": "30111111118",
     "environment": "homologation",
     "services": {"wsfe": {"expires_at": "2026-12-13T07:20:57-03:00", "valid": true},
                  "ws_sr_constancia_inscripcion": {"expires_at": "2026-12-13T07:20:58-03:00", "valid": true}}}]}
```

Si no hay, o le falta un servicio:

```
login(cuit="30111111118", services=["wsfe", "ws_sr_constancia_inscripcion"], environment="homologation")
→ {"session_id": "XYXih2hN7Ij2TAqU8Ze0rw", "reused_session": true,
   "services": {"wsfe": {"valid": true, "reused": true}, "ws_sr_constancia_inscripcion": {"valid": true, "reused": true}}}
```

Todas las llamadas que siguen llevan ese `session_id`; acá se omite.

## Qué ofrece un servicio

```
describe(service="wsfe")
→ {"methods": [{"method": "FECAEAConsultar", "read_only": true},
               {"method": "FECAEARegInformativo", "read_only": false}, ...]}

describe(service="wsfe", method="FECompUltimoAutorizado")
→ {"params": [{"name": "PtoVta", "type": "int", "required": true},
              {"name": "CbteTipo", "type": "int", "required": true}]}
```

Las credenciales no aparecen: las pone el server. Con `read_only: false`, `call` no lo llama.

## Padrón

Una empresa:

```
call(service="ws_sr_constancia_inscripcion", method="getPersona_v2", params={"idPersona": 30111111118})
→ {"response": {
     "datosGenerales": {"razonSocial": "GRANGY 'S S.A.", "tipoPersona": "JURIDICA",
                        "domicilioFiscal": {"direccion": "PERICO 772", "localidad": "FAUZON", ...}},
     "datosMonotributo": null,
     "datosRegimenGeneral": {"impuesto": [
        {"idImpuesto": 10, "descripcionImpuesto": "GANANCIAS SOCIEDADES", "estadoImpuesto": "AC"},
        {"idImpuesto": 30, "descripcionImpuesto": "IVA", "estadoImpuesto": "AC"}, ...]}}}
```

Impuesto 30 activo y sin monotributo: responsable inscripto (condición 1).

Cuando ARCA no da la constancia:

```
call(service="ws_sr_constancia_inscripcion", method="getPersona_v2", params={"idPersona": 20222222223})
→ {"response": {"datosGenerales": null,
     "errorConstancia": {"apellido": "VUGI EKOPO", "nombre": "TPST",
        "error": ["La constancia de inscripción se encuentra bloqueada porque el contribuyente ..."]}}}
```

Usá el nombre que trae, mostrá el `error` y preguntá la condición frente al IVA.

## Puntos de venta

```
call(service="wsfe", method="FEParamGetPtosVenta")
→ {"response": {"ResultGet": {"PtoVenta": [
     {"Nro": 501, "EmisionTipo": "CAEA", "Bloqueado": "N", "FchBaja": "NULL"},
     {"Nro": 701, "EmisionTipo": "CAEA - Ri Iva CONTINGENCIA", "Bloqueado": "N", "FchBaja": "NULL"}]},
   "Errors": null}}
```

Sirven los de `EmisionTipo` CAE, no bloqueados y sin `FchBaja`. En homologación solo hay CAEA: si no saben, usá el 1.

## Tablas

```
call(service="wsfe", method="FEParamGetTiposIva")
→ {"response": {"ResultGet": {"IvaTipo": [
     {"Id": "3", "Desc": "0%"}, {"Id": "4", "Desc": "10.5%"}, {"Id": "5", "Desc": "21%"}, ...]}}}

call(service="wsfe", method="FEParamGetCondicionIvaReceptor", params={"ClaseCmp": "A"})
→ {"response": {"ResultGet": {"CondicionIvaReceptor": [
     {"Id": 1, "Desc": "IVA Responsable Inscripto", "Cmp_Clase": "A"},
     {"Id": 6, "Desc": "Responsable Monotributo", "Cmp_Clase": "A"}, ...]}}}

call(service="wsfe", method="FEParamGetCotizacion", params={"MonId": "DOL"})
→ {"response": {"ResultGet": {"MonId": "DOL", "MonCotiz": 1188.58, "FchCotiz": "20261211"}}}
```

## Emitir

Cada comprobante se arma igual: primero `wsfe_build_voucher`, que no manda nada; resumen a la persona; y con su sí, `wsfe_authorize_voucher` con el mismo `voucher`.

### Factura B a consumidor final, importe con IVA incluido

«Facturale $1.210 a un consumidor final, productos.»

```
wsfe_build_voucher(voucher={
  "pos": 1, "voucher_type": 6, "concept": 1,
  "receiver": {"doc_type": 99, "doc_number": "0", "vat_condition": 5},
  "vat": [{"rate_id": 5, "gross": 1210}]})
→ {"number": 3818, "document_type": "FACTURAS B",
   "totals": {"net": "1000.00", "vat": "210.00", "total": "1210.00", ...},
   "vat": [{"rate_id": 5, "base": "1000.00", "amount": "210.00"}],
   "payload": {"FeCAEReq": {...}}}
```

Resumen:

> **Factura B 0001-00003818** · Homologación
> Emisor: GRANGY 'S S.A. (30111111118)
> Cliente: consumidor final
> Neto $1.000,00 · IVA 21% $210,00 · **Total $1.210,00**
> ¿La autorizo?

Con el sí:

```
wsfe_authorize_voucher(voucher={...el mismo...})
→ {"approved": true, "result": "A", "cae": "86501159197781", "cae_due": "2026-12-22",
   "pos": 1, "voucher_type": 6, "number": 3818,
   "observations": [], "errors": [], "events": []}
```

### Factura A con dos alícuotas, importes sin IVA

«A un responsable inscripto: $1.000 al 21% y $500 al 10,5%, más IVA.»

```
wsfe_build_voucher(voucher={
  "pos": 1, "voucher_type": 1, "concept": 1,
  "receiver": {"doc_type": 80, "doc_number": "20222222223", "vat_condition": 1},
  "vat": [{"rate_id": 5, "base": 1000}, {"rate_id": 4, "base": 500}]})
→ {"number": 4763, "document_type": "FACTURAS A",
   "totals": {"net": "1500.00", "vat": "262.50", "total": "1762.50", ...},
   "vat": [{"rate_id": 5, "base": "1000.00", "amount": "210.00"},
           {"rate_id": 4, "base": "500.00", "amount": "52.50"}]}
```

### Factura C de servicios a un DNI

«Monotributista, $50.000 de honorarios de diciembre al DNI 30123456.»

```
wsfe_build_voucher(voucher={
  "pos": 1, "voucher_type": 11, "concept": 2,
  "receiver": {"doc_type": 96, "doc_number": "30123456", "vat_condition": 5},
  "net": 50000, "service_from": "2026-12-01", "service_to": "2026-12-31"})
→ {"number": 52, "document_type": "FACTURAS C",
   "totals": {"net": "50000.00", "vat": "0.00", "total": "50000.00", ...}}
```

En el pedido van `FchServDesde` 20261201, `FchServHasta` 20261231 y `FchVtoPago` con la fecha de hoy, porque no se dio `payment_due`. La C no lleva `vat`.

### Factura A en dólares

```
wsfe_build_voucher(voucher={
  "pos": 1, "voucher_type": 1, "concept": 1,
  "receiver": {"doc_type": 80, "doc_number": "20222222223", "vat_condition": 1},
  "vat": [{"rate_id": 5, "base": 100}],
  "currency": "DOL", "currency_rate": 1050.5})
→ {"totals": {"net": "100.00", "vat": "21.00", "total": "121.00", ...}}
```

Los importes van en dólares. La cotización sale de `FEParamGetCotizacion`, o la da la persona. El pedido lleva `MonId` DOL, `MonCotiz` 1050.500000 y `CanMisMonExt` N (se paga en pesos; con `same_currency_payment: true`, S).

### Nota de crédito por el total de una factura

«Anulá la factura B 0001-00003818.» Primero el original:

```
call(service="wsfe", method="FECompConsultar",
     params={"FeCompConsReq": {"PtoVta": 1, "CbteTipo": 6, "CbteNro": 3818}})
→ {"response": {"ResultGet": {
     "Concepto": 1, "DocTipo": 99, "DocNro": 0, "CbteDesde": 3818, "CbteFch": "20261212",
     "ImpTotal": 1210.0, "ImpNeto": 1000.0, "ImpIVA": 210.0, "MonId": "PES",
     "CondicionIVAReceptorId": 5,
     "Iva": {"AlicIva": [{"Id": 5, "BaseImp": 1000.0, "Importe": 210.0}]},
     "Resultado": "A", "CodAutorizacion": "86501159197781", "FchVto": "20261222"}}}
```

La nota de crédito B (8) repite receptor e importes, y apunta al original:

```
wsfe_build_voucher(voucher={
  "pos": 1, "voucher_type": 8, "concept": 1,
  "receiver": {"doc_type": 99, "doc_number": "0", "vat_condition": 5},
  "vat": [{"rate_id": 5, "base": 1000}],
  "related": [{"voucher_type": 6, "pos": 1, "number": 3818, "voucher_date": "2026-12-12"}]})
→ {"number": 121, "document_type": "NOTAS DE CRÉDITO B",
   "totals": {"net": "1000.00", "vat": "210.00", "total": "1210.00", ...}}
```

Del original se toman las bases (`BaseImp`), no el bruto: así el IVA da igual al centavo. El CUIT del comprobante asociado, si no se da, es el del emisor.

## Consultar

El último autorizado de un tipo:

```
call(service="wsfe", method="FECompUltimoAutorizado", params={"PtoVta": 1, "CbteTipo": 6})
→ {"response": {"PtoVta": 1, "CbteTipo": 6, "CbteNro": 3818, "Errors": null}}
```

Uno puntual: ver `FECompConsultar` en la nota de crédito. Uno que no existe:

```
call(service="wsfe", method="FECompConsultar",
     params={"FeCompConsReq": {"PtoVta": 1, "CbteTipo": 6, "CbteNro": 999999}})
→ {"response": {"ResultGet": null,
     "Errors": {"Err": [{"Code": 602, "Msg": "No existen datos en nuestros registros para los parametros ingresados."}]}}}
```

## Errores frecuentes

| Qué pasa | Qué es |
|---|---|
| `Errors.Err` con `Code` 600, «No aparecio CUIT en lista de relaciones» | el certificado no está asociado a ese CUIT para el servicio. Con el certificado demo de homologación, operá como 30111111118 |
| `Code` 602 | sin resultados: el comprobante no existe |
| «got an unexpected keyword argument 'PtoVenta'» | un parámetro mal escrito. El error muestra la firma; si no, `describe` |
| «is not a read-only method» | `call` no emite. Para WSFE, `wsfe_build_voucher` y `wsfe_authorize_voucher` |
| «The ticket for wsfe expired» | el ticket de WSAA dura unas 12 horas: `login` de nuevo |
