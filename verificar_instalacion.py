# Verificador de instalación de «e-CF DGII para Odoo». Lo ejecuta verificar-instalacion.sh.
# Comprueba si las plantillas de este Odoo admiten el módulo y qué las modifica.
# SOLO LEE: nada se guarda. No lee contraseñas, claves, facturas ni contactos.
import os

import odoo
from lxml import etree
from odoo.modules.module import get_module_path

V = env["ir.ui.view"].sudo().with_context(active_test=False)
M = env["ir.module.module"].sudo()
D = env["ir.model.data"].sudo()
MODULO = "l10n_do_ecf_glecf"


def origen(vista):
    dato = D.search([("model", "=", "ir.ui.view"), ("res_id", "=", vista.id)], limit=1)
    return "%s.%s noupdate=%s" % (dato.module, dato.name, dato.noupdate) if dato else "SIN XMLID"


def combinada(vista):
    if hasattr(vista, "_get_combined_arch"):
        return vista._get_combined_arch()
    return etree.fromstring(vista.get_combined_arch())


def heredadas(vista, nivel=1):
    for hija in V.search([("inherit_id", "=", vista.id)], order="priority, id"):
        print("%s- id=%s %s activa=%s fecha=%s archivo=%s" % (
            "  " * nivel, hija.id, origen(hija), hija.active, hija.write_date, hija.arch_fs))
        heredadas(hija, nivel + 1)


def compatibilidad():
    fallos = 0
    plantillas = []
    for ruta in os.environ["GLECF_XML"].split(":"):
        if os.path.exists(ruta):
            plantillas.extend(etree.parse(ruta).getroot().iter("template"))
    for plantilla in plantillas:
        padre = env.ref(plantilla.get("inherit_id"), raise_if_not_found=False)
        if not padre:
            print("FALTA la plantilla %s" % plantilla.get("inherit_id"))
            fallos += 1
            continue
        arch = combinada(padre)
        for xpath in plantilla.iter("xpath"):
            expr = xpath.get("expr")
            if not arch.xpath(expr):
                print("NO ENCONTRADO en %s (%s): %s" % (plantilla.get("inherit_id"), plantilla.get("id"), expr))
                fallos += 1
    return fallos


def imprimir_qr():
    """Odoo dibuja el QR con reportlab. Con Odoo 18 en Ubuntu 24.04, reportlab 4
    sin rlPyCairo no dibuja ningún código de barras (Tuamini, 2026-12-01)."""
    try:
        env["ir.actions.report"].barcode("QR", "https://ecf.dgii.gov.do", width=100, height=100)
    except Exception as error:
        print("QR: FALLA. Odoo no puede dibujar codigos de barras: %s" % error)
        print("  -> Suele faltar rlPyCairo. En Ubuntu o Debian: sudo apt install python3-rlpycairo")
        print("  -> (con pip: pip install rlPyCairo) y reinicia Odoo.")
        return False
    print("QR: Odoo dibuja el codigo QR")
    return True


def probar_direccion():
    """Al hacer el PDF, Odoo pide el QR, el logo y el diseño a esta dirección."""
    from urllib.request import urlopen

    P = env["ir.config_parameter"].sudo()
    propia = P.get_param("report.url")
    direccion = propia or P.get_param("web.base.url")
    print("Direccion para imprimir: %s (%s)" % (direccion, "report.url" if propia else "web.base.url"))
    try:
        urlopen(direccion.rstrip("/") + "/web/login", timeout=10).close()
    except Exception as error:
        print("DIRECCION: FALLA. Este servidor no llega a %s: %s" % (direccion, error))
        if propia:
            print("  -> Prueba a borrar report.url en Ajustes > Tecnico > Parametros del sistema.")
        else:
            print("  -> Crea report.url con la direccion interna de Odoo, por ejemplo http://localhost:8069.")
        return False
    print("DIRECCION: el servidor llega a esa direccion")
    return True


print("=== VERIFICACION e-CF DGII ===")
print("Odoo %s" % odoo.release.version)
for nombre in ("l10n_do_glecf", MODULO, "web_studio"):
    m = M.search([("name", "=", nombre)], limit=1)
    print("Modulo %s: estado=%s instalada=%s archivo=%s ruta=%s" % (
        nombre, m.state, m.latest_version, m.installed_version, get_module_path(nombre)))

vieja = M.search([("name", "=", "l10n_do_accounting"), ("state", "=", "installed")], limit=1)
if vieja:
    # Hasta la 17.0.1.1.5 el modulo usaba l10n_do_accounting. La version nueva se
    # queda con sus datos al actualizar; otro modulo que la necesite lo impide.
    print()
    print("=== PASO DESDE LA VERSION ANTIGUA ===")
    print("Localizacion antigua instalada: l10n_do_accounting %s" % vieja.installed_version)
    otros = env["ir.module.module.dependency"].sudo().search([
        ("name", "=", "l10n_do_accounting"),
        ("module_id.state", "=", "installed"),
        ("module_id.name", "not in", (MODULO, "l10n_do_glecf")),
    ]).mapped("module_id.name")
    if otros:
        print("RESULTADO: NO ACTUALIZAR TODAVIA. Estos modulos necesitan l10n_do_accounting: %s" % ", ".join(sorted(otros)))
        print("Escribe a soporte@glecf.com con este informe.")
    else:
        print("RESULTADO: SE PUEDE ACTUALIZAR. Ningun otro modulo depende de l10n_do_accounting.")
        print("Sigue los pasos de «Si vienes de la 17.0.1.1.5 o anterior» del manual.")

instalado = M.search([("name", "=", MODULO), ("state", "=", "installed")], limit=1)
print()
print("=== COMPATIBILIDAD DE LAS PLANTILLAS ===")
if env.ref("l10n_do_glecf.informations", raise_if_not_found=False) is None:
    print("La localizacion l10n_do_glecf no esta instalada.")
elif instalado:
    print("El modulo ya esta instalado: no hace falta esta comprobacion.")
else:
    fallos = compatibilidad()
    print("RESULTADO: %s" % ("COMPATIBLE" if not fallos else "%s PUNTO(S) SIN ENCONTRAR" % fallos))

print()
print("=== CODIGO QR DE LA FACTURA ===")
qr_ok = imprimir_qr()
direccion_ok = probar_direccion()
if qr_ok and direccion_ok:
    print("RESULTADO QR: la factura saldra con el QR")

print()
print("=== MODULOS INSTALADOS FUERA DE ODOO ===")
for m in M.search([("state", "=", "installed")], order="name"):
    ruta = get_module_path(m.name) or ""
    if "/odoo/addons/" not in ruta:
        print("%s | %s | %s | %s" % (m.name, m.installed_version, m.author, ruta))

print()
print("=== PLANTILLAS DE LA FACTURA ===")
for nombre in ("informations", "report_invoice_document_inherited", "document_tax_totals", "report_invoice"):
    vista = env.ref("l10n_do_glecf." + nombre, raise_if_not_found=False)
    if not vista:
        print("%s: NO EXISTE" % nombre)
        continue
    print("%s: id=%s %s activa=%s fecha=%s" % (nombre, vista.id, origen(vista), vista.active, vista.write_date))
    heredadas(vista)

vista = env.ref("l10n_do_glecf.informations", raise_if_not_found=False)
if vista:
    print()
    print("=== ARQUITECTURA FINAL DE informations ===")
    print(etree.tostring(combinada(vista), encoding="unicode", pretty_print=True))

print("=== FIN ===")
env.cr.rollback()
