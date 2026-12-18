import base64
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import quote

import psycopg2
import pytz
# psycopg2 2.7 (Odoo 13) has no «errors» module: a write that clashes with
# another transaction raises this one.
from psycopg2.extensions import TransactionRollbackError as SerializationFailure

import odoo
from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config

from .ecf_builder import (
    DR_TZ,
    PURCHASE_TYPES,
    SUPPORTED_TYPES,
    TEST_SEQUENCE_EXPIRY,
    _origin,
    _sequence_expiry,
    build_ecf_data,
    ecf_type,
    ncf,
)
from .glecf_client import GlecfError

_logger = logging.getLogger(__name__)

# GLECF document status -> state shown in Odoo.
WAITING = {"received", "validated", "queued", "processing", "signed", "submitted", "pending"}
FINAL = {
    "accepted": "accepted",
    "accepted_conditional": "conditional",
    "rejected": "rejected",
}
# GLECF retries a signing, sending or status error this many times by itself.
GLECF_RETRIES = 3
# Invoices in these states may already be at the DGII: never back to draft.
LOCKED_STATES = ("sent", "accepted", "conditional", "review")


class AccountMove(models.Model):
    _inherit = "account.move"

    glecf_state = fields.Selection(
        selection=[
            ("to_send", "Por enviar"),
            ("sent", "Esperando a la DGII"),
            ("accepted", "Aceptado"),
            ("conditional", "Aceptado con observaciones"),
            ("rejected", "Rechazado"),
            ("error", "No enviado"),
            ("review", "Requiere revisión"),
        ],
        string="Estado del e-CF",
        copy=False,
        readonly=True,
        tracking=True,
    )
    # Set before calling GLECF and kept: if the answer is lost (a timeout), the
    # document may exist in GLECF, so the invoice must not change anymore.
    glecf_attempted = fields.Boolean(copy=False, readonly=True)
    # Someone pressed «Enviar a la DGII»: send it even without «Enviar al publicar».
    glecf_requested = fields.Boolean(copy=False, readonly=True)
    # The status GLECF gave the document, to know what «Reintentar» can do.
    glecf_remote_status = fields.Char(copy=False, readonly=True)
    # It never reached the DGII (not signed, or the DGII refused the
    # certificate when GLECF identified itself): «Reintentar envío» is safe.
    glecf_retryable = fields.Boolean(copy=False, readonly=True)
    # Rejected, and the DGII did not say the e-NCF is spent: it can be
    # corrected and sent again with the same number.
    glecf_ncf_reusable = fields.Boolean(copy=False, readonly=True)
    # When GLECF took it: while the DGII answer is fresh, the job checks more often.
    glecf_sent_at = fields.Datetime(copy=False, readonly=True)
    # With «Send on posting» the invoice goes out on its own: the button would
    # only make people think they have to press it (Jorge, 2026-10-29).
    glecf_auto_send = fields.Boolean(related="company_id.glecf_auto_send")
    # Without this nothing leaves Odoo: the invoice must say so, or it just
    # stays «to send» forever (2026-10-30).
    glecf_consent = fields.Boolean(related="company_id.glecf_consent")
    # An accepted e-CF cannot be deleted: say so before posting (2026-10-30).
    glecf_will_send = fields.Boolean(compute="_compute_glecf_will_send")
    # A credit note of an invoice with ITBIS, with no tax on any line: Indexa
    # creates them so with «Porcentaje» or «Importe» (2026-10-29).
    glecf_refund_missing_tax = fields.Boolean(compute="_compute_glecf_refund_missing_tax")
    glecf_last_check = fields.Datetime(copy=False, readonly=True)
    glecf_document_id = fields.Char(string="Documento en GLECF", copy=False, readonly=True)
    glecf_message = fields.Text(string="Mensaje del e-CF", copy=False, readonly=True)
    # The DGII verification link GLECF built from the signed XML. The printed
    # QR uses it instead of rebuilding it here, so it always matches what the
    # DGII received (same signing time, same total).
    glecf_qr_url = fields.Char(string="Enlace de verificación de la DGII", copy=False, readonly=True)
    # Why a credit or debit note is issued (RazonModificacion). Odoo 13 writes
    # the reason in «ref», and the localization puts the e-NCF there on posting.
    glecf_reason = fields.Char(string="Razón de la modificación", copy=False)
    # The first e-NCF of each type is typed on its first invoice, as in the
    # other versions: Odoo 13 numbers from a sequence, which starts there.
    glecf_first_number = fields.Char(
        string="Primer e-NCF", copy=False,
        help="El primer número de la secuencia que te autorizó la DGII para este "
             "tipo de comprobante. Solo se pide en la primera factura de cada tipo; "
             "después Odoo sigue solo.",
    )
    glecf_first_number_needed = fields.Boolean(compute="_compute_glecf_first_number_needed")

    @api.depends("l10n_do_ecf_security_code", "l10n_do_ecf_sign_date", "invoice_date", "glecf_qr_url")
    def _compute_l10n_do_electronic_stamp(self):
        super()._compute_l10n_do_electronic_stamp()
        # l10n_do_glecf writes the signing time as stored by Odoo, in UTC,
        # four hours off the time in the XML: the DGII check would not match.
        # Fully escaped: the report decodes it once, and the QR must hold the
        # link exactly as GLECF wrote it (a bare space would cut it short).
        for move in self.filtered(lambda m: m.glecf_qr_url and m.state == "posted"):
            move.l10n_do_electronic_stamp = quote(move.glecf_qr_url, safe="")

    def _glecf_sign_date_text(self):
        """Signing time as the DGII wants it printed: Dominican time, dd-mm-yyyy HH:MM:SS."""
        self.ensure_one()
        if not self.l10n_do_ecf_sign_date:
            return ""
        signed = pytz.utc.localize(self.l10n_do_ecf_sign_date).astimezone(DR_TZ)
        return signed.strftime("%d-%m-%Y %H:%M:%S")

    def _glecf_sequence_expiry_text(self):
        """The sequence expiry printed on the invoice: the same date sent to the
        DGII (in the test environment, the DGII's own 31-12-2028), not the one
        copied onto the invoice when it was created (2026-10-29)."""
        self.ensure_one()
        if self.company_id.l10n_do_ecf_service_env == "TesteCF":
            expiry = TEST_SEQUENCE_EXPIRY
        else:
            expiry = _sequence_expiry(self)
        return expiry.strftime("%d/%m/%Y") if expiry else ""

    @api.depends(
        "state", "type", "is_ecf_invoice", "l10n_latam_document_type_id",
        "journal_id", "company_id.glecf_auto_send", "company_id.glecf_consent",
    )
    def _compute_glecf_will_send(self):
        for move in self:
            move.glecf_will_send = bool(
                move.state == "draft"
                and move.is_ecf_invoice
                and move._glecf_own_number()
                and move.l10n_latam_document_type_id
                and ecf_type(move) in SUPPORTED_TYPES
                and move.type in move._glecf_move_types()
                and move.company_id.glecf_auto_send
                and move.company_id.glecf_consent
            )

    # -- Which invoices -------------------------------------------------------

    def _glecf_applies(self):
        self.ensure_one()
        return (
            self.state == "posted"
            and self.is_ecf_invoice
            and self._glecf_own_number()
            and ecf_type(self) in SUPPORTED_TYPES
            and self.type in self._glecf_move_types()
        )

    def _glecf_own_number(self):
        """The company numbers this document itself, with one of its e-NCF
        sequences. A vendor bill with the supplier's own e-NCF, typed by hand,
        is not issued by this company."""
        self.ensure_one()
        return bool(self._get_document_type_sequence())

    def _get_document_type_sequence(self):
        """One e-NCF count per type and company, whatever the journal: the
        localization counts per journal, and two journals of the same company
        would give the same e-NCF twice (the DGII authorizes one range per
        type)."""
        sequences = super()._get_document_type_sequence()
        if sequences and ecf_type(self) and self.l10n_latam_country_code == "DO":
            return sequences[:1]._glecf_same_type()._glecf_numbering()
        return sequences

    def _glecf_first_sequence(self):
        """The sequence this draft would start: the one of its type, when the
        company has never issued an e-CF of that type. Empty otherwise."""
        self.ensure_one()
        none = self.env["ir.sequence"]
        if not (
            self.state == "draft"
            and self.is_ecf_invoice
            and self.l10n_latam_document_type_id
            and ecf_type(self) in SUPPORTED_TYPES
            and self.type in self._glecf_move_types()
        ):
            return none
        sequence = self._get_document_type_sequence()
        # Posted before and back in draft: it keeps its number.
        if not sequence or (self.ref or "").startswith(sequence.prefix or "E"):
            return none
        return sequence if sequence._glecf_never_used() else none

    @api.depends("state", "type", "journal_id", "l10n_latam_document_type_id", "is_ecf_invoice", "ref")
    def _compute_glecf_first_number_needed(self):
        for move in self:
            move.glecf_first_number_needed = bool(move._glecf_first_sequence())

    def _glecf_start_sequences(self):
        """Before posting: the first invoice of each type starts its sequence
        at the number typed on it. Without it nothing stopped posting, and the
        invoice took a number the DGII never authorized."""
        started = set()
        for move in self:
            sequence = move._glecf_first_sequence()
            if not sequence or sequence.id in started:
                continue
            prefix = sequence.prefix or ""
            number = (move.glecf_first_number or "").strip().upper()
            if not number:
                raise UserError(_(
                    "Escribe el primer número fiscal de este tipo antes de confirmar "
                    "(empieza por %s). Debe ser el primero de la secuencia que te "
                    "autorizó la DGII."
                ) % prefix)
            if not re.match(r"^%s\d{10}$" % re.escape(prefix), number):
                raise UserError(_(
                    "%(number)s no es un e-NCF de este tipo: empieza por %(prefix)s "
                    "y lleva diez dígitos después, como %(prefix)s0000000001."
                ) % {"number": number, "prefix": prefix})
            sequence.sudo().write({"number_next_actual": int(number[len(prefix):])})
            started.add(sequence.id)

    def _glecf_in_company(self):
        """Odoo 13 has no with_company(): the company of the invoice goes in
        the context, so its accounts, taxes and sequences are the ones used."""
        self.ensure_one()
        return self.with_context(
            force_company=self.company_id.id, allowed_company_ids=self.company_id.ids
        )

    def _glecf_move_types(self):
        """Sales go out on customer invoices and notes; purchases, minor
        expenses and payments abroad on vendor bills."""
        if ecf_type(self) in PURCHASE_TYPES:
            return ("in_invoice",)
        return ("out_invoice", "out_refund")

    def _glecf_annulled_origin(self):
        """The note that annulled the document this note modifies, or the
        rejected document itself. The DGII refuses a note on either (code 615),
        and the e-NCF of the note would be lost (2026-10-30)."""
        self.ensure_one()
        origin = self.l10n_do_origin_ncf
        if not origin or ecf_type(self) not in ("33", "34"):
            return self.browse()
        same_company = [("company_id", "=", self.company_id.id), ("state", "=", "posted")]
        return self.search(same_company + [
            ("id", "!=", self.id),
            ("l10n_do_origin_ncf", "=", origin),
            ("l10n_do_ecf_modification_code", "=", "1"),
            ("glecf_state", "!=", "rejected"),
        ], limit=1) or self.search(same_company + [
            ("ref", "=", origin),
            ("glecf_state", "=", "rejected"),
        ], limit=1)

    def _glecf_report_lang(self):
        """The printed e-CF goes in Spanish whatever the language of the contact:
        new contacts often stay in English, and the invoice came out with English
        titles and dates (2026-10-30)."""
        self.ensure_one()
        installed = dict(self.env["res.lang"].get_installed())
        return next((code for code in ("es_DO", "es_419", "es_ES") if code in installed), False)

    def _glecf_line_itbis(self, line):
        """The ITBIS of a line for the printed e-CF. Withholdings do not count:
        a line with its ITBIS withheld showed 0.00 (2026-10-30)."""
        if self._glecf_printed_type() == "43":
            return 0.0
        group = self.env.ref("l10n_do.group_itbis")
        taxes = line.tax_ids.filtered(lambda tax: tax.tax_group_id == group and tax.amount > 0)
        price = line.price_unit * (1 - (line.discount or 0.0) / 100)
        computed = taxes.compute_all(price, quantity=line.quantity)
        return sum(tax["amount"] for tax in computed["taxes"])

    def _glecf_printed_type(self):
        """The e-CF type of the document, empty when it is not an e-CF."""
        prefix = self.l10n_latam_document_type_id.doc_code_prefix or ""
        return prefix[1:] if prefix[:1] == "E" else ""

    def _glecf_report_amounts(self):
        """Monto Gravado and Monto Exento for the printed e-CF, the ones sent
        to the DGII. A line with only a withholding counted as neither, and a
        minor expense printed as taxed what goes as exempt (2026-11-01)."""
        self.ensure_one()
        tipo = self._glecf_printed_type()
        lines = self.invoice_line_ids.filtered(lambda line: not line.display_type)
        if tipo == "43":
            return {"taxed": 0.0, "exempt": sum(lines.mapped("price_total"))}
        if tipo == "47":
            return {"taxed": 0.0, "exempt": sum(lines.mapped("price_subtotal"))}
        if tipo == "46":
            return {"taxed": sum(lines.mapped("price_subtotal")), "exempt": 0.0}
        group = self.env.ref("l10n_do.group_itbis")
        taxed = lines.filtered(
            lambda line: line.tax_ids.filtered(lambda tax: tax.tax_group_id == group and tax.amount > 0)
        )
        return {
            "taxed": sum(taxed.mapped("price_subtotal")),
            "exempt": sum((lines - taxed).mapped("price_subtotal")),
        }

    def _reverse_move_vals(self, default_values, cancel=True):
        values = super()._reverse_move_vals(default_values, cancel=cancel)
        # The credit note wizard of the localization passes the reason typed.
        if self.env.context.get("reason"):
            values["glecf_reason"] = self.env.context["reason"]
        return values

    def post(self):
        for move in self:
            annulled = move._glecf_annulled_origin()
            if annulled:
                raise UserError(_(
                    "%(ncf)s está anulado o rechazado (%(by)s). La DGII no acepta notas "
                    "sobre él, y el número de esta nota se perdería."
                ) % {
                    "ncf": move.l10n_do_origin_ncf,
                    "by": ncf(annulled) or annulled.name,
                })
            # Same rejection, same lost number (code 615, 2026-10-30).
            origin = _origin(move) if ecf_type(move) in ("33", "34") else False
            if origin and move.invoice_date and origin.invoice_date and move.invoice_date < origin.invoice_date:
                raise UserError(_(
                    "La fecha de esta nota no puede ser anterior a la de %(ncf)s (%(date)s): "
                    "la DGII la rechazaría y el número se perdería."
                ) % {"ncf": ncf(origin), "date": origin.invoice_date.strftime("%d/%m/%Y")})
        self._glecf_start_sequences()
        result = super().post()
        posted = self.filtered(lambda move: move.state == "posted")
        # An invoice that was not sent or was rejected, corrected and posted
        # again, goes out again with the same e-NCF: GLECF reprocesses its
        # document because the idempotency key is the same.
        to_send = posted.filtered(
            lambda move: move.glecf_state in (False, "error", "rejected") and move._glecf_applies()
        )
        if to_send:
            to_send.write({"glecf_state": "to_send", "glecf_message": False})
            # Never send inside the posting transaction: if it were rolled
            # back, the DGII would have a document Odoo does not. The job
            # runs right after the commit.
            if any(to_send.mapped("company_id.glecf_auto_send")):
                self._glecf_trigger_sync()
        return result

    def button_draft(self):
        for move in self:
            if move.glecf_state in LOCKED_STATES or (move.glecf_state == "to_send" and move.glecf_attempted):
                raise UserError(
                    _("%s ya se envió a GLECF y puede estar en la DGII: no se puede cambiar. "
                      "Si hace falta corregirla, emite una nota de crédito o de débito.") % move.name
                )
        # Back in draft, nothing must go out until it is posted again.
        self.filtered(lambda m: m.glecf_state in ("to_send", "error")).write({
            "glecf_state": False, "glecf_requested": False, "glecf_message": False,
        })
        return super().button_draft()

    # -- Sending --------------------------------------------------------------

    def action_glecf_send(self):
        """«Enviar a la DGII»: queue them and let the job send them.

        Sending here, in the user's request, would undo the invoices already
        delivered to GLECF if a later one failed, and a long list could run
        past the time Odoo gives a request.
        """
        moves = self.filtered(lambda m: m.glecf_state in ("to_send", "error") and m._glecf_applies())
        for company in moves.mapped("company_id"):
            company._glecf_check_ready()
        moves.write({"glecf_state": "to_send", "glecf_requested": True, "glecf_message": False})
        if moves:
            self._glecf_trigger_sync()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "info",
                "title": _("e-CF"),
                "message": _("%s e-CF se enviarán a la DGII en un momento.") % len(moves)
                if moves else _("No hay e-CF por enviar en lo seleccionado."),
            },
        }

    def action_glecf_retry(self):
        """Send again a document GLECF could not sign (e.g. no certificate yet)."""
        for move in self.filtered(lambda m: m.glecf_state == "review" and m.glecf_retryable):
            move.company_id._glecf_check_ready()
            move.write({
                "glecf_state": "to_send", "glecf_requested": True, "glecf_message": False,
                "glecf_retryable": False,
            })
        self._glecf_trigger_sync()
        return True

    def action_glecf_correct(self):
        """«Corregir la factura»: back to draft a rejected e-CF whose number
        can be used again, or one that never left because of a wrong line
        (2026-10-30). The Dominican localization only lets cancelled invoices
        go back to draft, and cancelling would void the number."""
        moves = self.filtered(lambda m: m.state == "posted" and (
            m.glecf_state == "error" or (m.glecf_state == "rejected" and m.glecf_ncf_reusable)
        ))
        moves.write({"glecf_ncf_reusable": False})
        return moves.button_draft()

    def action_glecf_refresh(self):
        for move in self.filtered(lambda m: m.glecf_state == "sent"):
            move._glecf_refresh()
        return True

    def _glecf_idempotency_key(self):
        # The e-NCF goes in the key: a copy of this database (with the same
        # uuid) or a new number on the same invoice never takes the document
        # of another invoice.
        db_uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid", "")
        return "odoo-%s-%s-%s" % (db_uuid.replace("-", "")[:12], self.id, ncf(self))

    def _glecf_send(self):
        self.ensure_one()
        if not self._glecf_applies():
            # Back in draft or cancelled since it was queued.
            self.write({"glecf_state": False, "glecf_requested": False})
            return
        mismatch = self.company_id._glecf_rnc_mismatch_message() or self.company_id._glecf_not_issuer_message()
        if mismatch:
            self._glecf_fail(mismatch)
            return
        try:
            ecf_data = build_ecf_data(self)
        except UserError as error:
            self._glecf_fail(error.args[0])
            return
        payload = {
            "idempotency_key": self._glecf_idempotency_key(),
            "ecf_data": ecf_data,
        }
        self.write({"glecf_attempted": True})
        # Kept before calling GLECF: if this write clashes with someone saving
        # the invoice, it fails here, before anything is sent. Seen on
        # 2026-10-29: the send ran while the posting was still being saved,
        # GLECF got the e-CF and the invoice stayed «to send», unlocked.
        self.env.cr.commit()
        try:
            answer = self.company_id._glecf_client().submit(payload)
        except GlecfError as error:
            if error.transient:
                # GLECF did not answer: maybe it never got it, maybe it did.
                # The same key makes the next try safe either way.
                self._glecf_note(_("GLECF no respondió (%s). Se reintentará solo en unos minutos.") % error.message)
                return
            self._glecf_fail(error.message)
            return

        self.write({
            "glecf_document_id": answer.get("id"),
            "glecf_sent_at": fields.Datetime.now(),
            "glecf_state": "sent",
            "glecf_attempted": False,
            "glecf_requested": False,
            "glecf_message": False,
        })
        if (answer.get("status") or "").lower() in WAITING:
            self.message_post(body=_("e-CF enviado a GLECF. Esperando la respuesta de la DGII."))
        # The answer to a submission is short (no security code, QR or XML,
        # and no error detail): read the whole document.
        self._glecf_refresh()

    def _glecf_fail(self, message):
        # A clear answer: whatever GLECF has, it is not a lost document.
        self.write({
            "glecf_state": "error", "glecf_message": message,
            "glecf_attempted": False, "glecf_requested": False,
        })
        self.message_post(body=_("El e-CF no se envió: %s") % message)

    def _glecf_note(self, message):
        """Show a message on the invoice, once, without changing its state."""
        if self.glecf_message != message:
            self.write({"glecf_message": message})
            self.message_post(body=message)

    # -- Reading the answer ---------------------------------------------------

    def _glecf_refresh(self):
        self.ensure_one()
        if not self.glecf_document_id:
            return
        self.write({"glecf_last_check": fields.Datetime.now()})
        try:
            document = self.company_id._glecf_client().get_document(self.glecf_document_id)
        except GlecfError as error:
            _logger.info("GLECF status of %s not available: %s", self.name, error.message)
            return
        self._glecf_apply(document)

    def _glecf_apply(self, document):
        """Update the invoice with what GLECF says about its document."""
        status = (document.get("status") or "").lower()
        self.write({"glecf_remote_status": status})
        encf = document.get("encf")
        if encf and ncf(self) and encf != ncf(self):
            self._glecf_review(
                _("GLECF devolvió el comprobante %(theirs)s, no el %(ours)s de esta factura. "
                  "No se ha tocado nada: escribe a soporte@glecf.com.")
                % {"theirs": encf, "ours": ncf(self)}
            )
            return
        if status in WAITING:
            return
        if status.startswith("error_"):
            self._glecf_apply_error(document, status)
            return
        state = FINAL.get(status)
        if not state:
            return

        self.company_id._glecf_set_environment(document.get("environment"))
        values = {
            "glecf_state": state,
            "glecf_message": document.get("dgii_response_message") or False,
            "glecf_attempted": False,
        }
        if document.get("security_code"):
            values["l10n_do_ecf_security_code"] = document["security_code"]
        if document.get("qr_url"):
            values["glecf_qr_url"] = document["qr_url"]
        sign_date = _parse_sign_date(document.get("signature_date"))
        if sign_date:
            values["l10n_do_ecf_sign_date"] = sign_date
        if document.get("xml_signed"):
            values["l10n_do_ecf_edi_file"] = base64.b64encode(document["xml_signed"].encode())
            values["l10n_do_ecf_edi_file_name"] = "%s.xml" % ncf(self)
        self.write(values)

        if state == "rejected":
            reason = values["glecf_message"] or "-"
            if str(document.get("dgii_response_code") or "") == "145":
                reason += _(". La fecha de vencimiento de la secuencia no es la que autorizó la DGII: "
                            "corrígela en Ajustes > Facturación > Configurar las secuencias e-NCF")
            # The DGII says whether a rejected e-NCF is spent; usually it is.
            used = document.get("secuencia_utilizada")
            if used is True:
                body = _("La DGII rechazó el e-CF: %s. Ese e-NCF ya quedó usado y no se puede volver "
                         "a enviar: cancela esta factura y duplícala para emitirla con otro número.") % reason
            elif used is False:
                body = _("La DGII rechazó el e-CF: %s. El e-NCF se puede volver a usar: pulsa «Corregir "
                         "la factura», corrige lo que haga falta y confírmala otra vez.") % reason
            else:
                body = _("La DGII rechazó el e-CF: %s. Pulsa «Corregir la factura», corrige lo que haga "
                         "falta y confírmala otra vez: se reenviará con el mismo e-NCF. Si la DGII responde "
                         "que esa secuencia ya se usó, cancela esta factura y créala de nuevo para que tome "
                         "otro número.") % reason
            self.write({"glecf_message": body, "glecf_ncf_reusable": used is not True})
        elif state == "conditional":
            body = _("La DGII aceptó el e-CF con observaciones: %s") % (values["glecf_message"] or "-")
        else:
            body = _("La DGII aceptó el e-CF.")
        self.message_post(body=body)

    def _glecf_apply_error(self, document, status):
        message = document.get("last_error") or document.get("message") or status
        if status == "error_validation":
            # Bad data: it never reached the DGII. Correct and post again.
            self._glecf_fail(message)
        elif status == "error_signature":
            # Never reached the DGII either; usually there is no certificate yet.
            self._glecf_review(
                _("GLECF no pudo firmar el e-CF: %s. Revisa el certificado digital en Ajustes "
                  "y pulsa «Reintentar envío».") % message,
                retryable=True,
            )
        elif document.get("reintentable"):
            # The DGII refused the certificate when GLECF identified itself:
            # nothing was sent, so trying again is safe once it is fixed.
            self._glecf_review(self._glecf_certificate_refused_text(message), retryable=True)
        elif (document.get("retry_count") or 0) >= GLECF_RETRIES:
            # Sending or the DGII answer failed and GLECF stopped retrying. It
            # may be at the DGII: nobody resends it from here.
            self._glecf_review(
                _("GLECF no pudo confirmar este e-CF con la DGII: %s. Escribe a soporte@glecf.com "
                  "para revisarlo; no lo vuelvas a emitir.") % message
            )
        else:
            self._glecf_note(_("GLECF lo está reintentando: %s") % message)

    @staticmethod
    def _glecf_certificate_refused_text(message):
        """What to do when the DGII refuses the certificate, without the jargon."""
        quoted = re.search(r"[\"«]([^\"»]+)[\"»]", message or "")
        dgii = quoted.group(1).strip() if quoted else (message or "")
        if "delegad" in dgii.lower():
            return _(
                "La DGII no aceptó el certificado: la persona del certificado todavía no puede firmar "
                "por la empresa («%s»). El administrador de e-CF de la empresa debe darle el rol de "
                "Firmante en la Oficina Virtual de la DGII (Delegación de e-CF > Delegación de Roles). "
                "El comprobante no llegó a la DGII: cuando esté hecho, pulsa «Reintentar envío»."
            ) % dgii
        return _(
            "La DGII no aceptó el certificado: «%s». El comprobante no llegó a la DGII: revisa el "
            "certificado y pulsa «Reintentar envío»."
        ) % dgii

    def _glecf_review(self, message, retryable=False):
        self.write({
            "glecf_state": "review", "glecf_message": message, "glecf_requested": False,
            "glecf_retryable": retryable,
        })
        self.message_post(body=message)

    def _glecf_notify_change(self):
        """Tell the screens showing this invoice that its e-CF status changed,
        so they reload on their own (static/src/js/glecf_refresh.js)."""
        users = self.create_uid | self.invoice_user_id | self.write_uid
        partners = users.filtered(lambda u: not u.share).mapped("partner_id")
        # Also who follows the invoice: the job itself is the last to write it.
        partners |= self.message_partner_ids.filtered(
            lambda p: any(not user.share for user in p.user_ids)
        )
        for partner in partners:
            self.env["bus.bus"].sendone(
                (self.env.cr.dbname, "res.partner", partner.id),
                {"type": "glecf_move_updated", "ids": self.ids},
            )

    @api.depends("type", "reversed_entry_id", "invoice_line_ids.tax_ids")
    def _compute_glecf_refund_missing_tax(self):
        for move in self:
            origin = move.reversed_entry_id
            lines = move.invoice_line_ids.filtered(lambda line: not line.display_type)
            move.glecf_refund_missing_tax = bool(
                move.type in ("out_refund", "in_refund")
                and origin and origin.amount_tax
                and lines and not lines.mapped("tax_ids")
            )

    def action_glecf_add_origin_tax(self):
        """Put the tax of the original invoice on the credit note lines with none."""
        for move in self.filtered(lambda m: m.state == "draft" and m.glecf_refund_missing_tax):
            origin_lines = move.reversed_entry_id.invoice_line_ids.filtered(
                lambda line: not line.display_type
            )
            tax_sets = {line.tax_ids for line in origin_lines}
            if len(tax_sets) != 1:
                raise UserError(_(
                    "La factura original lleva impuestos distintos en sus líneas: pon a cada línea de "
                    "la nota de crédito el que le corresponda."
                ))
            taxes = tax_sets.pop()
            # Through the invoice, so Odoo 13 rebuilds its tax lines.
            move.write({"invoice_line_ids": [
                (1, line.id, {"tax_ids": [(6, 0, taxes.ids)]})
                for line in move.invoice_line_ids
                if not line.display_type and not line.tax_ids
            ]})
        return True

    # -- Background job -------------------------------------------------------

    def _glecf_trigger_sync(self):
        """Run the job as soon as this transaction is saved.

        Odoo 13 cannot wake a scheduled job up on demand (that came with
        Odoo 15), so the same job runs on a thread of its own, started after
        the commit: never inside the posting transaction. It takes the lock of
        the scheduled job, so both never run at once, and if it cannot start
        (server stopping, lock busy) the pass of every minute sends the e-CF.
        """
        if config["test_enable"] or getattr(threading.current_thread(), "testing", False):
            return
        dbname = self.env.cr.dbname
        self.env.cr.after("commit", lambda: _start_sync(dbname))

    @api.model
    def _glecf_wait_answers(self, moves, seconds=30):
        """Ask for the answer right after sending. The DGII takes seconds and
        Odoo's job runner only wakes up once a minute, so the invoice stayed
        «waiting» for that minute with the answer ready (2026-10-30)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.env.cr.commit()
            moves.invalidate_cache()
            waiting = moves.filtered(lambda move: move.glecf_state == "sent")
            if not waiting:
                return
            time.sleep(3)
            for move in waiting:
                try:
                    move._glecf_in_company()._glecf_refresh()
                    if move.glecf_state != "sent":
                        move._glecf_notify_change()
                    self.env.cr.commit()
                except SerializationFailure:
                    self.env.cr.rollback()
                except Exception:
                    self.env.cr.rollback()
                    _logger.exception("GLECF: answer of %s not read", move.display_name)

    def _cron_glecf_sync(self, batch=50):
        """Send what is waiting and read the answers of what was sent.

        It runs right after an invoice is posted (_glecf_trigger_sync) and,
        as a safety net, every minute.

        Each invoice is committed on its own, so a failure never undoes the
        invoices sent before it, and one that breaks never stops the rest.
        Searches run as superuser: the job serves every company.
        """
        moves = self.sudo()
        to_send = [
            ("state", "=", "posted"),
            ("glecf_state", "=", "to_send"),
            ("company_id.glecf_consent", "=", True),
            ("company_id.glecf_api_key", "!=", False),
            "|", ("glecf_requested", "=", True), ("company_id.glecf_auto_send", "=", True),
        ]
        pending = moves.search(to_send, order="id", limit=batch)
        # Never checked first, then the ones checked longest ago. Odoo 13 does
        # not take «nulls first» in an order.
        waiting = moves.search(
            [("glecf_state", "=", "sent"), ("glecf_last_check", "=", False)], order="id", limit=batch * 2
        )
        if len(waiting) < batch * 2:
            waiting += moves.search(
                [("glecf_state", "=", "sent"), ("glecf_last_check", "!=", False)],
                order="glecf_last_check, id", limit=batch * 2 - len(waiting),
            )
        for move, step, wanted in (
            [(m, "_glecf_send", "to_send") for m in pending]
            + [(m, "_glecf_refresh", "sent") for m in waiting]
        ):
            # Up to three tries: right after posting, the invoice is often
            # still being saved and the first write clashes. Trying again is
            # safe: the «attempted» write comes before calling GLECF, and a
            # second call with the same key gets back the same document.
            for attempt in range(3):
                try:
                    # A fresh look at the invoice: it may have changed since the
                    # search (just posted, sent by another worker, back to draft).
                    self.env.cr.commit()
                    move.invalidate_cache()
                    if move.glecf_state != wanted:
                        break
                    getattr(move._glecf_in_company(), step)()
                    if move.glecf_state != wanted:
                        move._glecf_notify_change()
                    self.env.cr.commit()
                    break
                except SerializationFailure:
                    self.env.cr.rollback()
                    time.sleep(2)
                except Exception:
                    self.env.cr.rollback()
                    _logger.exception("GLECF: %s failed for %s", step, move.display_name)
                    break
        self._glecf_wait_answers(pending)
        # What is left of the plan changes with every e-CF sent: read it again
        # for the companies that sent something, and once a day for every
        # connected company (a company that is not an issuer today may be one
        # tomorrow).
        day_ago = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        stale = self.env["res.company"].sudo().search([
            ("glecf_api_key", "!=", False),
            "|", ("glecf_account_checked", "=", False), ("glecf_account_checked", "<", day_ago),
        ])
        # The e-CF the companies received, as draft vendor bills.
        receiving = self.env["res.company"].sudo().search([
            ("glecf_api_key", "!=", False), ("glecf_receive", "=", True),
        ])
        for company in receiving:
            try:
                company._glecf_fetch_received()
            except Exception:
                self.env.cr.rollback()
                _logger.exception("GLECF: received e-CF of %s not brought", company.name)
        for company in pending.mapped("company_id") | stale:
            try:
                company._glecf_refresh_account()
                self.env.cr.commit()
            except Exception:
                self.env.cr.rollback()
                _logger.info("GLECF: plan of %s not available", company.name)


def _parse_sign_date(text):
    """'dd-mm-yyyy HH:MM:SS' in Dominican time -> naive UTC for Odoo."""
    if not text:
        return False
    try:
        local = datetime.strptime(text.strip(), "%d-%m-%Y %H:%M:%S")
    except ValueError:
        return False
    return DR_TZ.localize(local).astimezone(pytz.utc).replace(tzinfo=None)


# -- The job, right after posting ---------------------------------------------

_sync_guard = threading.Lock()
# Database -> True when another run was asked for while one was going.
_sync_running = {}


def _start_sync(dbname):
    """One thread per database: a request that arrives while it runs makes it
    run once more, instead of starting a second one."""
    with _sync_guard:
        if dbname in _sync_running:
            _sync_running[dbname] = True
            return
        _sync_running[dbname] = False
    thread = threading.Thread(target=_run_sync, args=(dbname,), name="glecf-sync")
    thread.daemon = True
    thread.start()


def _run_sync(dbname):
    threading.current_thread().dbname = dbname
    try:
        while True:
            _sync_once(dbname)
            with _sync_guard:
                if not _sync_running.get(dbname):
                    return
                _sync_running[dbname] = False
    except Exception:
        _logger.exception("GLECF: the e-CF were not sent right away; the pass of every minute will")
    finally:
        with _sync_guard:
            _sync_running.pop(dbname, None)


def _sync_once(dbname, patience=45):
    registry = odoo.registry(dbname)
    with api.Environment.manage(), registry.cursor() as lock_cr:
        env = api.Environment(lock_cr, SUPERUSER_ID, {})
        cron = env.ref("l10n_do_ecf_glecf.ir_cron_glecf_sync", raise_if_not_found=False)
        if not cron:
            return
        # The same lock Odoo takes to run the scheduled job: while one of the
        # two runs, the other waits or skips its turn.
        deadline = time.monotonic() + patience
        while True:
            try:
                lock_cr.execute(
                    "SELECT id FROM ir_cron WHERE id = %s FOR UPDATE NOWAIT",
                    [cron.id], log_exceptions=False,
                )
                break
            except psycopg2.OperationalError:
                lock_cr.rollback()
                if time.monotonic() > deadline:
                    return
                time.sleep(2)
        with registry.cursor() as cr:
            api.Environment(cr, SUPERUSER_ID, {})["account.move"]._cron_glecf_sync()
