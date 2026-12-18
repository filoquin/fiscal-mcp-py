# Ejemplos de uso

Cómo se trabaja con fiscal-mcp desde un asistente (Claude, por ejemplo): qué le pide la persona, qué tools llama el asistente y qué contesta. Los datos son de homologación, con el certificado demo y el CUIT 30111111118.

Las llamadas con sus parámetros y respuestas completas están en [skills/facturar-arca/ejemplos.md](../skills/facturar-arca/ejemplos.md).

## Consejos para pedir

- **El entorno.** Si no decís nada, se trabaja en homologación. Para producción, decilo: «en producción, facturale…».
- **El CUIT.** Si tenés más de uno autorizado, decí con cuál: «como 30111111118…».
- **Lo que emite se confirma.** Antes de pedir un CAE el asistente muestra el comprobante y espera tu «sí». Consultar no pide confirmación.
- **Pedí en palabras de negocio.** No hace falta saber el código del comprobante ni el nombre del método: el asistente los busca.

## Conectarse

> **Persona:** Conectate a ARCA con el CUIT 30111111118.

El asistente llama a `list_sessions` para ver si ya hay una sesión y, si no, a `login` con los servicios que va a necesitar (`wsfe` y `ws_sr_constancia_inscripcion`).

> **Asistente:** Listo, conectado en **homologación** como 30111111118, con facturación y constancia de inscripción. Los tickets vencen mañana a las 7:20.

## Saber quién es un contribuyente

> **Persona:** ¿Quién es el CUIT 30111111118? ¿Qué factura le corresponde?

`call` a `ws_sr_constancia_inscripcion`, método `getPersona_v2`.

> **Asistente:** Es **GRANGY 'S S.A.**, persona jurídica, con domicilio en Perico 772, Fauzon. Tiene IVA activo y no es monotributista: es **responsable inscripto**. Si sos responsable inscripto, le corresponde una **factura A**.

Si ARCA tiene la constancia bloqueada, el asistente lo dice y te pregunta la condición frente al IVA en vez de suponerla.

## Facturar

> **Persona:** Facturale $1.210 a un consumidor final, productos.

1. `wsfe_build_voucher`: arma la factura B sin mandarla. El server calcula el número siguiente, el neto y el IVA.
2. El asistente muestra el resumen y pregunta.

> **Asistente:**
> **Factura B 0001-00003818** · Homologación
> Emisor: GRANGY 'S S.A. (30111111118)
> Cliente: consumidor final
> Neto $1.000,00 · IVA 21% $210,00 · **Total $1.210,00**
> ¿La autorizo?

> **Persona:** Sí.

3. `wsfe_authorize_voucher` con el mismo comprobante.

> **Asistente:** Autorizada. **CAE 86501159197781**, vence el 22/12/2026.

Otros pedidos que funcionan igual:

- «A un responsable inscripto, CUIT 20222222223: $1.000 al 21% y $500 al 10,5%, más IVA.» → factura A con dos alícuotas.
- «Soy monotributista: $50.000 de honorarios de diciembre al DNI 30123456.» → factura C de servicios, con el período facturado.
- «Factura A por USD 100 más IVA al 20222222223, cotización del día.» → el asistente busca la cotización con `FEParamGetCotizacion` y la muestra antes de confirmar.

## Anular una factura

> **Persona:** Anulá la factura B 0001-00003818.

1. `call` a `FECompConsultar` para traer la original.
2. `wsfe_build_voucher` de una nota de crédito B con los mismos importes, asociada a la factura.
3. Resumen y confirmación, como al facturar.

> **Asistente:** Voy a emitir la **Nota de crédito B 0001-00000121** por $1.210,00 (neto $1.000,00 + IVA $210,00), asociada a la factura B 0001-00003818 del 12/12/2026. ¿La autorizo?

## Consultar lo emitido

> **Persona:** ¿Cuál fue la última factura B del punto de venta 1?

`call` a `FECompUltimoAutorizado` y, para el detalle, `FECompConsultar`.

> **Asistente:** La última es la **B 0001-00003818**, del 12/12/2026, a consumidor final por $1.210,00. CAE 86501159197781.

> **Persona:** Traeme la 999999.

> **Asistente:** ARCA no tiene esa factura (error 602: no existen datos para esos parámetros).

Por ahora se consulta de a un comprobante: ARCA no tiene un método para listar las facturas de un período.

## Explorar un servicio

Sirve para cualquier servicio registrado, aunque no tenga una skill.

> **Persona:** ¿Qué se puede consultar en factura de exportación?

`describe` sobre `wsfex`.

> **Asistente:** El servicio `wsfex` tiene métodos de consulta de comprobantes (`FEXGetCMP`, `FEXGetLast_CMP`) y de tablas: monedas, países, incoterms, unidades de medida, cotizaciones. Emitir (`FEXAuthorize`) no se hace desde acá. ¿Querés que te traiga alguna tabla?

> **Persona:** Las monedas.

`call` a `FEXGetPARAM_MON`, y el asistente muestra la lista.

## Ver si ARCA está funcionando

> **Persona:** ¿Anda facturación electrónica?

`service_status` sobre `wsfe`. No pide sesión ni certificado.

> **Asistente:** Sí: el servidor de aplicación, la base y la autenticación de `wsfe` responden OK en homologación.

## Leer el Domicilio Fiscal Electrónico

El servicio es `veconsumerws` (ARCA lo llama WSCCOMU). El certificado tiene que estar asociado a ese servicio; si no, el login contesta «Computador no autorizado a acceder al servicio». El login y los listados están probados en homologación, con un buzón vacío; abrir una comunicación real, todavía no.

> **Persona:** ¿Tengo algo nuevo de ARCA?

`call` a `consultarComunicaciones`. Listar no marca nada como leído:

```json
{"filter": {"estado": 1, "fechaDesde": "2026-11-20", "fechaHasta": "2026-12-18"}}
```

- `estado`: 1 no leída, 2 leída. Sin él, vienen todas.
- Fechas `YYYY-MM-DD`, con un período de hasta 31 días y hasta 360 días hacia atrás. Para un rango más largo se hacen varias consultas.
- Viene paginado, de a 10 si no se manda `resultadosPorPagina`: si `totalPaginas` es mayor que 1, se repite con `pagina`.

> **Asistente:** Tenés 2 sin leer: una de Mis Facilidades del 15/12 y una intimación del 17/12, con adjunto. Si abro la intimación, **quedás notificado hoy** y empiezan a correr los plazos. ¿La abro?

Solo con un sí explícito, `dfe_open_communication` con su `idComunicacion` (y `include_attachments` para traer los archivos).

Abrir una comunicación, por la web o por acá, perfecciona la notificación ese día. Si no se abre, queda notificada igual a las 0 horas del lunes siguiente a que estuvo disponible. En los dos casos, si cae en día inhábil pasa al hábil siguiente ([RG 4280](https://www.argentina.gob.ar/normativa/nacional/norma-312678/texto), art. 7).

## Seguir importaciones (en preparación)

Los servicios de aduana (`wconsdeclaracion`, `wconsrecaudacion`) ya están registrados, pero no están probados con datos: hace falta un CUIT que ARCA tenga registrado como importador. Así se piensa usar:

> **Persona:** ¿Qué despachos de importación tengo abiertos este año?

`call` a `DetalladaListaDeclaraciones` con el CUIT de la empresa como importador (`TipoAgente` y `Rol` en `IMEX`) y el rango de fechas.

> **Persona:** ¿En qué está el despacho 26001IC04000123X? ¿Está trabado?

El número es inventado, para mostrar el formato. `DetalladaEstado`, y `BloqueosLista` o `Intervenciones3OrgLista` si hay algo pendiente.

> **Persona:** ¿Cuánto pagamos de tributos en ese despacho?

`DetalladaLiquidaciones` de `wconsdeclaracion` o `ConsultarVepXDestinacion` de `wconsrecaudacion`.

ARCA rechaza el mismo método si se lo llama más de una vez cada 2 segundos con el mismo CUIT (error 6013). Al recorrer muchos despachos hay que espaciar las consultas.
