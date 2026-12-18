// A notice and the screen behind it refreshed, in one go (2026-12-17).
// Odoo 13 has "display_notification" but it cannot refresh the screen after
// it (that came with Odoo 15), so «Comprobar conexión» and «Subir a GLECF»
// reloaded the whole page and said nothing.
odoo.define("l10n_do_ecf_glecf.notify", function (require) {
    "use strict";

    var core = require("web.core");

    function glecfNotify(parent, action) {
        var params = action.params || {};
        parent.displayNotification({
            type: params.type || "info",
            title: params.title || "",
            message: params.message || "",
            sticky: !!params.sticky,
        });
        var controller = parent.getCurrentController && parent.getCurrentController();
        var current = parent.getCurrentAction && parent.getCurrentAction();
        var widget = controller && controller.widget;
        // The window the button was pressed in («Subir certificado») closes.
        if (parent.currentDialogController) {
            if (!parent._closeDialog) {
                // Closing it this way reloads the record behind it.
                return {type: "ir.actions.act_window_close"};
            }
            parent._closeDialog({silent: true});
        }
        // Settings is a record never saved: reloading it brings nothing new,
        // so its action is opened again, as its menu does.
        if (current && current.id && current.res_model === "res.config.settings") {
            return parent.doAction(current.id, {clear_breadcrumbs: true});
        }
        if (widget && widget.reload && widget.mode !== "edit") {
            widget.reload();
        }
    }

    core.action_registry.add("glecf_notify", glecfNotify);
});
