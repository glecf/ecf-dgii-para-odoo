// Reload an invoice on screen when GLECF changes its e-CF status (2026-10-29).
// Before, the status only changed after reloading the page by hand.
// Odoo 13: the notifications of the bus arrive through the "notification"
// event of the bus service, and the screen is reloaded from its controller.
odoo.define("l10n_do_ecf_glecf.refresh", function (require) {
    "use strict";

    var WebClient = require("web.WebClient");

    WebClient.include({
        show_application: function () {
            var self = this;
            return this._super.apply(this, arguments).then(function () {
                self.call("bus_service", "onNotification", self, self._onGlecfNotification);
                self.call("bus_service", "startPolling");
            });
        },

        _onGlecfNotification: function (notifications) {
            var ids = [];
            _.each(notifications, function (notification) {
                var message = notification[1];
                if (message && message.type === "glecf_move_updated") {
                    ids = ids.concat(message.ids || []);
                }
            });
            if (!ids.length) {
                return;
            }
            var controller = this.action_manager && this.action_manager.getCurrentController();
            var widget = controller && controller.widget;
            if (!widget || widget.modelName !== "account.move" || !widget.reload) {
                return;
            }
            // Never while somebody is typing: a reload would drop the changes.
            if (widget.mode === "edit") {
                return;
            }
            var state = widget.model && widget.model.get(widget.handle, {raw: true});
            var shown = widget.viewType === "list" ||
                (widget.viewType === "form" && state && _.contains(ids, state.res_id));
            if (shown) {
                widget.reload();
            }
        },
    });
});
