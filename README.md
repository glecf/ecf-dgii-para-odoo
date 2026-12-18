# e-CF DGII para Odoo: facturación electrónica en República Dominicana

Módulo de **facturación electrónica para Odoo en República Dominicana**. Envía a
la **DGII** (Dirección General de Impuestos Internos) las facturas que publicas
en Odoo como **comprobantes fiscales electrónicos (e-CF)**, tal como exige la
**Ley núm. 32-23 de Facturación Electrónica** y su reglamento, el **Decreto
587-24**.

> **Solo con un plan de pago de GLECF** (Plan Basic, Plan Pro o plan a
> medida). El módulo se descarga gratis, también en la
> [tienda de Odoo](https://apps.odoo.com/apps/modules/13.0/l10n_do_ecf_glecf),
> pero el Plan Gratis de GLECF no incluye Odoo. Planes:
> [glecf.com/precios](https://glecf.com/precios/).

> **En mejora continua.** El módulo funciona y se sigue ampliando. El manual,
> con capturas: [docs/manual.md](docs/manual.md).

## Versiones de Odoo

Funciona en **Odoo 13, 16, 17, 18, 19 y 20, Community y Enterprise**. Necesitas
un servidor propio u Odoo.sh: Odoo Online no admite módulos externos. Cada
versión tiene su rama, y esta es la de **Odoo 13**.

> **Odoo 13:** probado en Odoo 13 Community. En Enterprise 13 usa las mismas
> piezas (todas son de Community), pero no se ha podido probar en un Odoo 13
> Enterprise real: si es tu caso, escríbenos antes a soporte@glecf.com.

| Tu Odoo | Rama | Tienda de Odoo | Localización dominicana |
|---|---|---|---|
| Odoo 20 | [20.0](https://github.com/glecf/ecf-dgii-para-odoo/tree/20.0) | [20.0](https://apps.odoo.com/apps/modules/20.0/l10n_do_ecf_glecf) | Incluida |
| Odoo 19 | [19.0](https://github.com/glecf/ecf-dgii-para-odoo/tree/19.0) | [19.0](https://apps.odoo.com/apps/modules/19.0/l10n_do_ecf_glecf) | Incluida |
| Odoo 18 | [18.0](https://github.com/glecf/ecf-dgii-para-odoo/tree/18.0) | [18.0](https://apps.odoo.com/apps/modules/18.0/l10n_do_ecf_glecf) | Incluida |
| Odoo 17 | [17.0](https://github.com/glecf/ecf-dgii-para-odoo/tree/17.0) | [17.0](https://apps.odoo.com/apps/modules/17.0/l10n_do_ecf_glecf) | Incluida |
| Odoo 16 | [16.0](https://github.com/glecf/ecf-dgii-para-odoo/tree/16.0) | [16.0](https://apps.odoo.com/apps/modules/16.0/l10n_do_ecf_glecf) | Incluida |
| Odoo 13 | [13.0](https://github.com/glecf/ecf-dgii-para-odoo/tree/13.0) | [13.0](https://apps.odoo.com/apps/modules/13.0/l10n_do_ecf_glecf) | Incluida |

## Cómo funciona

Confirmas la factura en Odoo, y [GLECF](https://glecf.com) la firma con tu
certificado digital y la envía a la DGII. El certificado se guarda en GLECF, no
en Odoo: si ya lo subiste a GLECF (por ejemplo, al certificarte), Odoo lo
enseña solo; si no, se sube desde los Ajustes de Odoo.

## Qué hace

- Envía los **diez tipos de e-CF** de la DGII:
  - de venta: E31 Crédito Fiscal, E32 Consumo, E33 Nota de Débito, E34 Nota de
    Crédito, E44 Regímenes Especiales, E45 Gubernamental y E46 Exportaciones;
  - desde la factura de proveedor: E41 Compras, E43 Gastos Menores y E47 Pagos
    al Exterior, con las retenciones de ITBIS e ISR que tengas en Odoo.
- Revisa la factura antes de enviarla: si falta el RNC del cliente o la fecha de
  vencimiento de la secuencia, lo dice en Odoo, no en un rechazo de la DGII.
- Reúne en una sola lista las **secuencias e-NCF** de todos los tipos, con su
  último número y su vencimiento, y avisa de las fechas que nadie ha revisado.
- Trae los **e-CF que te mandan tus proveedores** como facturas de proveedor en
  borrador (y sus notas de crédito y débito, enlazadas a la factura), con el
  e-NCF del proveedor listo para el 606 y el XML adjunto. Desde la factura los
  aceptas o los rechazas: la respuesta va a la DGII y al proveedor.
- Imprime la factura con lo que pide la DGII: código QR de consulta, código de
  seguridad y fecha y hora de la firma digital. Guarda el XML firmado.
- Usa los datos de tu empresa en Odoo: nombre, RNC y dirección van al registro
  de GLECF y a cada e-CF.
- Enseña en Ajustes el certificado que GLECF tiene de tu empresa, y deja subirlo
  desde ahí si todavía no está.
- Muestra en Ajustes tu plan de GLECF y cuántos comprobantes te quedan este mes.
- Muestra el estado ante la DGII en cada factura y en el listado.
- No deja volver a borrador una factura ya enviada a la DGII.

Factura en pesos dominicanos o en otra moneda (dólares, euros…): una factura en
otra moneda se declara a la DGII en pesos con la tasa de Odoo, y lleva aparte
sus importes originales, como pide la DGII.

## Instalación

**En Odoo.sh:** desde la
[tienda de Odoo](https://apps.odoo.com/apps/modules/13.0/l10n_do_ecf_glecf),
con tu sesión, pulsa *Deploy on Odoo.sh*; o añade este repositorio como
submódulo de tu rama.

**En un servidor propio** con Odoo 13. La localización dominicana ya viene en
este repositorio:

```bash
git clone -b 13.0 https://github.com/glecf/ecf-dgii-para-odoo.git
```

Añade esa carpeta al `addons_path` de Odoo, reinicia Odoo, actualiza la lista de
aplicaciones e instala **e-CF DGII para Odoo**. La localización se instala con
él. Las dos carpetas van juntas: `l10n_do_ecf_glecf` y `l10n_do_glecf`.

**Si tu Odoo 13 ya usa la localización dominicana de Indexa**
(`l10n_do_accounting`, con o sin `l10n_do_debit_note`): `l10n_do_glecf` es ese
mismo código con otro nombre, y al instalarse **se queda con lo que ya tienes**
(tipos de comprobante, secuencias, facturas, permisos) sin copiar ni borrar
nada. Haz antes una copia de seguridad. Si otro módulo tuyo depende de
`l10n_do_accounting`, la instalación se detiene sin cambiar nada y te lo dice:
escríbenos a soporte@glecf.com.

**Varias empresas en el mismo Odoo:** cada empresa se conecta con su propia
cuenta de GLECF (la de su RNC), y lleva sus secuencias y su certificado. El
módulo no envía nada de una empresa con la clave de otra.

Si el PDF de la factura sale sin QR o sin diseño, mira la sección «La factura
impresa» del [manual](docs/manual.md).

## Verificar antes de instalar

Si la instalación da un error, o si tu factura está personalizada, comprueba tu
Odoo desde la carpeta de este repositorio:

```bash
git pull
sh verificar-instalacion.sh
```

Solo lee: no instala ni cambia nada. Dice si tus plantillas admiten el módulo, qué
las modifica, y deja el informe en la terminal para copiarlo. Si te pide
contraseña, es la de `sudo`.
Si tienes varias bases, indica cuál: `sh verificar-instalacion.sh NOMBRE_BASE`.
Sirve con Odoo instalado en el servidor y con Odoo en Docker. Si tienes varios
contenedores: `sh verificar-instalacion.sh --contenedor NOMBRE`.

## Puesta en marcha

1. En *Ajustes > Usuarios y empresas > Empresas*, abre tu empresa y marca
   *Es Emisor Electrónico*, debajo del RNC. Sin esa casilla, Odoo ofrece los
   comprobantes de talonario (B01, B02…) y no los electrónicos (E31, E32…).
2. Ve a *Ajustes > Facturación > Facturación electrónica (e-CF)* (en
   Enterprise, *Ajustes > Contabilidad*) y pulsa *Conectar con GLECF*. Se abre
   GLECF: inicia sesión, elige el **ambiente** y pulsa *Autorizar*. Vuelves a
   Odoo ya conectado, sin copiar ninguna clave.

   El ambiente se elige ahí, en GLECF, y empieza siempre en *Pruebas
   internas*. Si la DGII ya te tiene como emisor electrónico y quieres facturar
   de verdad, elige *Producción*. Si todavía no, Producción no está disponible:
   conecta en Pruebas y completa la certificación en GLECF.

   ¿Aún no tienes cuenta? Pulsa *Crear una cuenta gratis en GLECF*. El registro
   se abre con el nombre, el RNC, la dirección, el teléfono y el correo de tu
   empresa tal como están en Odoo. Confirma tu correo, contrata un plan de pago
   (el Plan Gratis no incluye Odoo) y vuelve a pulsar *Conectar con GLECF*.
3. El módulo comprueba que la cuenta de GLECF sea la del mismo RNC que tu
   empresa en Odoo: si no, no envía nada, porque la DGII lo rechazaría. Si
   prefieres, también puedes pegar a mano una clave de API creada en GLECF.
4. Mira el certificado en Ajustes. Si ya está en GLECF, sale su nombre y su
   vencimiento, y no hay nada que hacer. Si no, pulsa *Subir certificado*,
   elige tu certificado digital (.p12) y escribe su contraseña. Va directo a
   GLECF, que lo guarda cifrado; Odoo no guarda ni el archivo ni la contraseña.
5. Pulsa *Configurar las secuencias e-NCF* y pon a cada tipo la fecha de
   vencimiento que autorizó la DGII. El primer número de cada tipo se escribe
   en su primera factura; después Odoo sigue solo.
6. Acepta el envío de tus facturas a GLECF.
7. Publica tus facturas como siempre. Cada e-CF se firma y se envía a la DGII
   solo, en unos segundos, y la respuesta vuelve a la factura.

**Antes de pasar a Producción**, lee «Pasar a Producción» en el
[manual](docs/manual.md): explica qué pasa con las facturas de prueba hechas en
el mismo Odoo, y por qué cada tipo de comprobante se emite desde un solo
programa.

## Direcciones para la DGII

Tus e-CF salen por la API de GLECF (`api.glecf.com`). Para que los e-CF de tus
proveedores y las aprobaciones comerciales lleguen a GLECF, en la DGII se
registran estas direcciones. En cada caja se escribe **solo `api.glecf.com`**:
la DGII ya pone `https://` y completa el resto.

| Campo de la DGII | Qué escribir |
|---|---|
| URL Recepción ECF | `api.glecf.com` |
| URL Aprobación Comercial | `api.glecf.com` |
| URL Autentificación (opcional) | `api.glecf.com` |

Si ya eres emisor electrónico, se cambian en la Oficina Virtual, en
«Mantenimiento Directorio de Facturadores Electrónicos». Si te estás
certificando, van en el Portal de Certificación, durante el set de pruebas. El
módulo te dice en Ajustes si ya están registradas.

## Tus datos

Nada sale de Odoo hasta que lo aceptas en Ajustes. Al enviar un e-CF se mandan a
GLECF su número, fechas, importes, líneas y los datos de tu empresa y de tu
cliente. Tus facturas siguen en tu Odoo: si dejas GLECF, nada en Odoo queda
bloqueado. Ver la [política de privacidad](https://glecf.com/privacidad/).

## Soporte

Escribe a soporte@glecf.com.

## Licencia

El módulo `l10n_do_ecf_glecf`: Odoo Proprietary License v1.0 (ver `LICENSE` y
`COPYRIGHT`).

La localización `l10n_do_glecf` es una adaptación del código libre
`l10n_do_accounting` de iterativo LLC e Indexa, bajo su licencia LGPL-3 (ver
`l10n_do_glecf/LICENSE`). Lleva otro nombre para no confundirse con la original
ni con otros módulos que usan ese mismo nombre.
