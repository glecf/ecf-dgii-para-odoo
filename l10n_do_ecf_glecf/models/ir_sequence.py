from datetime import date

from odoo import api, fields, models

# The e-CF types a company issues itself: every sales type, and the three
# a buyer issues on a vendor bill (purchases, minor expenses, payments abroad).
PURCHASE_TYPES_ISSUED = ("E41", "E43", "E47")


class IrSequence(models.Model):
    """The e-NCF sequence of each e-CF type, as l10n_do_glecf keeps it in
    Odoo 13: one Odoo sequence per journal and type.

    l10n_do_glecf fills the expiry date by itself with 31 December of the
    next year. The DGII rejects an e-CF whose sequence expiry does not match
    the authorization, so a date nobody has looked at is flagged until
    someone confirms it.
    """

    _inherit = "ir.sequence"

    glecf_expiry_confirmed = fields.Boolean(
        string="Revisada",
        help="La fecha de vencimiento se comprobó con la secuencia que autorizó la DGII.",
    )
    glecf_expiry_unchecked = fields.Boolean(compute="_compute_glecf_expiry_unchecked")
    glecf_last_number = fields.Char(string="Último e-NCF usado", compute="_compute_glecf_last_number")
    glecf_next_number = fields.Char(string="Siguiente e-NCF", compute="_compute_glecf_next_number")

    def _glecf_same_type(self):
        """The sequences of this e-CF type in the company: the localization
        keeps one per journal, but the DGII authorizes one expiry per type."""
        self.ensure_one()
        return self.search([
            ("company_id", "=", self.company_id.id),
            ("l10n_latam_journal_id", "!=", False),
            ("l10n_latam_document_type_id", "=", self.l10n_latam_document_type_id.id),
        ])

    def _glecf_reference(self):
        """Of the sequences of one type, the one that tells its expiry: the
        last one somebody confirmed or, if nobody has, the oldest."""
        confirmed = self.filtered("glecf_expiry_confirmed").sorted(
            lambda row: (row.write_date or row.create_date, row.id), reverse=True
        )
        return (confirmed or self.sorted("id"))[:1]

    def _glecf_numbering(self):
        """Of the sequences of one type, the one that numbers: the one that
        has gone furthest. The localization keeps one per journal, each
        counting on its own, but the DGII authorizes one range per type: two
        journals would give the same e-NCF twice."""
        return self.sorted(lambda row: (-row.number_next_actual, row.id))[:1]

    def _glecf_never_used(self):
        """Nobody has set where this type starts, and the company has no
        document of it: its first invoice asks for the first e-NCF."""
        self.ensure_one()
        if self.number_next_actual != 1:
            return False
        return not self.env["account.move"].sudo().search_count([
            ("company_id", "=", self.company_id.id),
            ("l10n_latam_document_type_id", "=", self.l10n_latam_document_type_id.id),
            ("state", "in", ("posted", "cancel")),
            ("ref", "=like", (self.prefix or "") + "%"),
        ])

    @api.model
    def _glecf_issued_domain(self, companies):
        """One row per type, the one that numbers. With several journals every
        type showed once per journal, each with its own count."""
        rows = self.search([
            ("company_id", "in", companies.ids),
            ("l10n_latam_journal_id", "!=", False),
            ("l10n_latam_document_type_id.doc_code_prefix", "=like", "E%"),
            "|",
            ("l10n_latam_journal_id.type", "=", "sale"),
            ("l10n_latam_document_type_id.doc_code_prefix", "in", PURCHASE_TYPES_ISSUED),
        ])
        by_type = {}
        for row in rows:
            key = (row.company_id.id, row.l10n_latam_document_type_id.id)
            by_type[key] = by_type.get(key, self.browse()) | row
        references = self.browse()
        for same_type in by_type.values():
            references |= same_type._glecf_numbering()
        return [("id", "in", references.ids)]

    @api.depends("expiration_date", "glecf_expiry_confirmed")
    def _compute_glecf_expiry_unchecked(self):
        for rec in self:
            created = (rec.create_date or fields.Datetime.now()).date()
            # The localization sets 31 December of the year after the server
            # started: the one of the creation year or, started in another
            # year, the one before.
            defaults = (date(created.year + 1, 12, 31), date(created.year, 12, 31))
            rec.glecf_expiry_unchecked = bool(
                rec.l10n_latam_journal_id
                and not rec.glecf_expiry_confirmed
                and rec.expiration_date in defaults
            )

    def _compute_glecf_last_number(self):
        moves = self.env["account.move"]
        for rec in self:
            # Each type is numbered per company, across journals.
            last = moves.search([
                ("company_id", "=", rec.company_id.id),
                ("l10n_latam_document_type_id", "=", rec.l10n_latam_document_type_id.id),
                ("state", "=", "posted"),
                ("ref", "=like", (rec.prefix or "") + "%"),
            ], order="ref desc", limit=1) if rec.l10n_latam_journal_id else moves
            rec.glecf_last_number = last.ref or False

    @api.depends("prefix", "padding", "number_next_actual")
    def _compute_glecf_next_number(self):
        for rec in self:
            rec.glecf_next_number = "%s%s" % (
                rec.prefix or "", str(rec.number_next_actual or 0).zfill(rec.padding or 0)
            )

    def _glecf_is_ecf(self):
        return bool(self.l10n_latam_journal_id) and (
            self.l10n_latam_document_type_id.doc_code_prefix or ""
        ).startswith("E")

    @api.model_create_multi
    def create(self, vals_list):
        rows = super().create(vals_list)
        # A new journal takes the expiry already set for the type, not the
        # date the localization makes up.
        for row in rows.filtered(lambda r: r._glecf_is_ecf()):
            reference = (row._glecf_same_type() - rows)._glecf_reference()
            if reference:
                super(IrSequence, row).write({
                    "expiration_date": reference.expiration_date,
                    "glecf_expiry_confirmed": reference.glecf_expiry_confirmed,
                })
        return rows

    def write(self, vals):
        # Whoever changes the date has looked at it.
        if "expiration_date" in vals and "glecf_expiry_confirmed" not in vals:
            vals = dict(vals, glecf_expiry_confirmed=True)
        res = super().write(vals)
        # The expiry and the next number belong to the type: they go to
        # every journal.
        shared = {
            name: vals[name]
            for name in ("expiration_date", "glecf_expiry_confirmed", "number_next_actual")
            if name in vals
        }
        if shared:
            others = self.browse()
            for row in self.filtered(lambda r: r._glecf_is_ecf()):
                others |= row._glecf_same_type()
            others -= self
            if others:
                super(IrSequence, others).write(shared)
        return res
