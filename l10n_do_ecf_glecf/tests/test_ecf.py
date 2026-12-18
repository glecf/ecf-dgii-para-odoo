from unittest import mock

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from ..models.ecf_builder import build_ecf_data, ncf
from ..models.glecf_client import GlecfClient


@tagged("post_install", "-at_install")
class TestEcfOdoo13(TransactionCase):
    """What changes in Odoo 13: the e-NCF comes from an Odoo sequence and is
    kept in «ref», invoices are posted with post(), and nothing is sent until
    the job runs. GLECF is never called: its client is replaced."""

    def setUp(self):
        super().setUp()
        do = self.env.ref("base.do")
        self.company = self.env["res.company"].create({
            "name": "Empresa de prueba e-CF",
            "vat": "123456789",
            "country_id": do.id,
            "street": "Calle 1",
            "city": "Santo Domingo",
            "currency_id": self.env.ref("base.DOP").id,
        })
        self.env.user.write({"company_ids": [(4, self.company.id)], "company_id": self.company.id})
        self.env.ref("l10n_do.do_chart_template").try_loading_for_current_company()
        self.company.write({
            "l10n_do_ecf_issuer": True,
            "glecf_api_key": "glecf_prueba",
            "glecf_consent": True,
            "glecf_account_rnc": "123456789",
        })
        journals = self.env["account.journal"].search([
            ("company_id", "=", self.company.id), ("type", "in", ("sale", "purchase")),
        ])
        journals.filtered(lambda j: not j.l10n_latam_use_documents).write({"l10n_latam_use_documents": True})
        self.sale_journals = journals.filtered(lambda j: j.type == "sale")
        self.partner = self.env["res.partner"].create({
            "name": "Cliente Fiscal SRL",
            "vat": "40229590076",
            "country_id": do.id,
            "is_company": True,
            "l10n_do_dgii_tax_payer_type": "taxpayer",
        })
        self.tax = self.env["account.tax"].search([
            ("company_id", "=", self.company.id), ("type_tax_use", "=", "sale"),
            ("amount", "=", 18), ("price_include", "=", False),
        ], limit=1)
        # The job commits after each invoice: not inside a test.
        patcher = mock.patch("odoo.sql_db.Cursor.commit", lambda cursor: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _invoice(self, journal=None, price=1000.0):
        move = self.env["account.move"].create({
            "type": "out_invoice",
            "partner_id": self.partner.id,
            "journal_id": (journal or self.sale_journals[0]).id,
            "invoice_date": fields.Date.today(),
            "invoice_line_ids": [
                (0, 0, {"name": "Servicio", "quantity": 2, "price_unit": price, "tax_ids": [(6, 0, self.tax.ids)]}),
                (0, 0, {"name": "Exento", "quantity": 1, "price_unit": 50.0, "tax_ids": [(6, 0, [])]}),
            ],
        })
        if move.glecf_first_number_needed:
            move.glecf_first_number = "E310000000101"
        move.post()
        return move

    def test_01_number_and_data(self):
        move = self._invoice()
        self.assertEqual(move.l10n_latam_document_type_id.doc_code_prefix, "E31")
        self.assertRegex(ncf(move), r"^E31\d{10}$")
        self.assertEqual(move.glecf_state, "to_send")
        data = build_ecf_data(move)
        header = data["Encabezado"]
        self.assertEqual(header["IdDoc"]["eNCF"], move.ref)
        self.assertEqual(header["IdDoc"]["TipoeCF"], "31")
        self.assertEqual(header["Emisor"]["RNCEmisor"], "123456789")
        self.assertEqual(header["Comprador"]["RNCComprador"], "40229590076")
        self.assertEqual(header["Totales"]["MontoGravadoI1"], "2000.00")
        self.assertEqual(header["Totales"]["TotalITBIS1"], "360.00")
        self.assertEqual(header["Totales"]["MontoExento"], "50.00")
        self.assertEqual(header["Totales"]["MontoTotal"], "2410.00")
        self.assertEqual([item["IndicadorFacturacion"] for item in data["DetallesItems"]], ["1", "4"])

    def test_02_one_count_per_type(self):
        """Two sales journals of the same company never give the same e-NCF."""
        other = self.sale_journals[0].copy({"name": "Otra sucursal", "code": "SUC2"})
        other.l10n_latam_use_documents = True
        first = self._invoice()
        second = self._invoice(journal=other)
        third = self._invoice()
        numbers = [int(ncf(move)[3:]) for move in (first, second, third)]
        self.assertEqual(numbers, [numbers[0], numbers[0] + 1, numbers[0] + 2])
        rows = self.env["ir.sequence"].search(self.env["ir.sequence"]._glecf_issued_domain(self.company))
        self.assertEqual(len(rows.filtered(lambda row: row.prefix == "E31")), 1)

    def test_03_send_accept_and_lock(self):
        move = self._invoice()
        document = {
            "id": "doc-1", "status": "accepted", "encf": move.ref, "environment": "testecf",
            "security_code": "AbC123", "signature_date": "17-12-2026 10:00:00",
            "qr_url": "https://glecf.com/consulta?x=1 2",
            "xml_signed": "<ECF/>",
        }
        with mock.patch.object(GlecfClient, "submit", return_value={"id": "doc-1", "status": "received"}) as submit, \
                mock.patch.object(GlecfClient, "get_document", return_value=document):
            move._glecf_send()
        payload = submit.call_args[0][0]
        self.assertTrue(payload["idempotency_key"].endswith(move.ref))
        self.assertEqual(move.glecf_state, "accepted")
        self.assertEqual(move.l10n_do_ecf_security_code, "AbC123")
        self.assertEqual(move.company_id.l10n_do_ecf_service_env, "TesteCF")
        self.assertEqual(move._glecf_sign_date_text(), "17-12-2026 10:00:00")
        self.assertIn("%20", move.l10n_do_electronic_stamp)
        with self.assertRaises(UserError):
            move.button_draft()

    def test_04_other_company_key_sends_nothing(self):
        self.company.glecf_account_rnc = "987654321"
        move = self._invoice()
        with mock.patch.object(GlecfClient, "submit") as submit:
            move._glecf_send()
        submit.assert_not_called()
        self.assertEqual(move.glecf_state, "error")

    def test_05_credit_note_keeps_reason(self):
        move = self._invoice()
        wizard = self.env["account.move.reversal"].with_context(
            active_model="account.move", active_ids=move.ids,
        ).create({"reason": "Devolución de prueba", "l10n_do_ecf_modification_code": "3", "refund_method": "refund"})
        wizard._onchange_move_id()
        note = self.env["account.move"].browse(wizard.reverse_moves()["res_id"])
        self.assertTrue(note.glecf_first_number_needed)
        note.glecf_first_number = "E340000000007"
        note.post()
        self.assertEqual(ncf(note), "E340000000007")
        reference = build_ecf_data(note)["InformacionReferencia"]
        self.assertEqual(reference["NCFModificado"], move.ref)
        self.assertEqual(reference["RazonModificacion"], "Devolución de prueba")

    def test_06_first_number_on_first_invoice(self):
        """The first invoice of a type asks for its first e-NCF and starts the
        sequence there; the next one follows on its own."""
        move = self.env["account.move"].create({
            "type": "out_invoice",
            "partner_id": self.partner.id,
            "journal_id": self.sale_journals[0].id,
            "invoice_date": fields.Date.today(),
            "invoice_line_ids": [
                (0, 0, {"name": "Servicio", "quantity": 1, "price_unit": 100.0, "tax_ids": [(6, 0, self.tax.ids)]}),
            ],
        })
        self.assertTrue(move.glecf_first_number_needed)
        with self.assertRaises(UserError):
            move.post()
        move.glecf_first_number = "E320000000001"
        with self.assertRaises(UserError):
            move.post()
        move.glecf_first_number = "e310000000250"
        move.post()
        self.assertEqual(ncf(move), "E310000000250")
        following = self._invoice()
        self.assertFalse(following.glecf_first_number)
        self.assertEqual(ncf(following), "E310000000251")
