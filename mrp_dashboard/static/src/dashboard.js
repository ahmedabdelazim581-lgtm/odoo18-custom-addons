/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class MrpDashboard extends Component {
    static template = "mrp_dashboard.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ orders: [], scrap: [], components: [] });
        onWillStart(() => this.load());
    }

    async load() {
        Object.assign(this.state, await this.orm.call("mrp.dashboard", "get_data", []));
    }

    get nearlyDone() {
        return this.state.orders.filter((o) => o.progress >= 75).length;
    }

    openOrder(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "mrp.production",
            res_id: id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("mrp_dashboard.main", MrpDashboard);
