# Contrato

El contrato de cada servicio es su WSDL: nombres, tipos y estructura los lee zeep. Acá queda solo lo que el WSDL no dice:

- `services.yaml`: web services de ARCA, con su URL de producción y de homologación.
- `document_types.yaml`: tipos de comprobante de ARCA con su letra y su clase (factura, nota de débito, nota de crédito). Los usa la emisión para saber cuándo va el período asociado.

Se editan a mano.
