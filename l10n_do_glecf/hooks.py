import logging

from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# In Odoo 13 the Dominican localization came in two modules.
OLD = ("l10n_do_accounting", "l10n_do_debit_note")
NEW = "l10n_do_glecf"
# Left in the database by pre_init_hook for post_init_hook, in the same run.
MARK = "l10n_do_glecf.took_over"


def pre_init_hook(cr):
    """Take over a database that has l10n_do_accounting installed.

    Many Dominican companies on Odoo 13 already work with l10n_do_accounting
    (and l10n_do_debit_note). This module is that same code under another
    name. Without this step, installing it next to the old ones would create
    every view, group and document type a second time.

    Nothing is copied or deleted: what the old modules created (their records,
    their views, their constraints) is handed to this one by renaming its
    owner. The tables and the columns are the same, so the invoices and the
    sequences are not touched.
    """
    cr.execute(
        "SELECT id, name FROM ir_module_module WHERE name IN %s "
        "AND state IN ('installed', 'to upgrade')",
        (OLD,),
    )
    old = cr.fetchall()
    if not old:
        return
    old_ids = tuple(row[0] for row in old)
    old_names = tuple(row[1] for row in old)

    # Another module that needs the old ones would be left without them.
    cr.execute(
        """SELECT DISTINCT m.name FROM ir_module_module_dependency d
             JOIN ir_module_module m ON m.id = d.module_id
            WHERE d.name IN %s AND m.name NOT IN %s
              AND m.state IN ('installed', 'to upgrade', 'to install')""",
        (old_names, OLD + (NEW, "l10n_do_ecf_glecf")),
    )
    others = [row[0] for row in cr.fetchall()]
    if others:
        raise UserError(
            "No se puede instalar todavía: estos módulos necesitan %s y dejarían "
            "de funcionar: %s. Escribe a soporte@glecf.com."
            % (" o ".join(old_names), ", ".join(others))
        )

    cr.execute("SELECT id FROM ir_module_module WHERE name = %s", (NEW,))
    new_id = cr.fetchone()[0]

    # A leftover of a failed try would clash with the names taken over below.
    cr.execute("DELETE FROM ir_model_data WHERE module = %s", (NEW,))
    # The two old modules name the same record now and then (the models both
    # extend): one name is enough.
    cr.execute(
        """DELETE FROM ir_model_data d USING ir_model_data k
            WHERE d.module IN %s AND k.module IN %s AND d.id > k.id
              AND d.name = k.name AND d.model = k.model AND d.res_id = k.res_id""",
        (old_names, old_names),
    )
    cr.execute(
        "UPDATE ir_model_data SET module = %s WHERE module IN %s", (NEW, old_names)
    )
    moved = cr.rowcount
    cr.execute(
        "UPDATE ir_model_constraint SET module = %s WHERE module IN %s",
        (new_id, old_ids),
    )
    cr.execute(
        "UPDATE ir_model_relation SET module = %s WHERE module IN %s",
        (new_id, old_ids),
    )

    # Report templates are found by their key, and other views call them by name.
    for name in old_names:
        old_dot, new_dot = name + ".", NEW + "."
        cr.execute(
            "UPDATE ir_ui_view SET key = replace(key, %s, %s) WHERE key LIKE %s",
            (old_dot, new_dot, old_dot + "%"),
        )
        cr.execute(
            "UPDATE ir_ui_view SET arch_db = replace(arch_db, %s, %s) "
            "WHERE arch_db LIKE %s",
            (old_dot, new_dot, "%" + old_dot + "%"),
        )

    # The old modules stay on disk but no longer own anything.
    cr.execute(
        "UPDATE ir_module_module SET state = 'uninstalled', latest_version = NULL "
        "WHERE id IN %s",
        (old_ids,),
    )
    cr.execute("DELETE FROM ir_config_parameter WHERE key = %s", (MARK,))
    cr.execute(
        "INSERT INTO ir_config_parameter (key, value) VALUES (%s, %s)",
        (MARK, ",".join(old_names)),
    )
    _logger.info("%s took over %s records of %s", NEW, moved, ", ".join(old_names))


def took_over(cr):
    """Whether this install took over the old modules; cleans up after it.

    While the old modules are still loaded in this same run, Odoo writes a few
    names again under them. They own nothing any more: remove them.
    """
    cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", (MARK,))
    row = cr.fetchone()
    if not row:
        return False
    cr.execute("DELETE FROM ir_config_parameter WHERE key = %s", (MARK,))
    cr.execute(
        "DELETE FROM ir_model_data WHERE module IN %s", (tuple(row[0].split(",")),)
    )
    return True
