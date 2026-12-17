from odoo import models


class AccountDebitNote(models.TransientModel):
    _inherit = "account.debit.note"

    def _prepare_default_values(self, move):
        """Keep the reason typed: Odoo 13 writes it in «ref», where the
        localization puts the e-NCF when the note is posted."""
        values = super()._prepare_default_values(move)
        if self.reason:
            values["glecf_reason"] = self.reason
        return values
