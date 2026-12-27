/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class MrpSimulator extends Component {
    static template = "mrp_dashboard.Simulator";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.state = useState({ products: [], productId: "", qty: 100, result: null, busy: false });
        onWillStart(async () => {
            this.state.products = await this.orm.call("mrp.simulator", "get_products", []);
        });
    }

    reset() {
        this.state.result = null;
    }

    async simulate() {
        const qty = Math.floor(Number(this.state.qty));
        if (!this.state.productId || qty < 1) {
            return;
        }
        this.state.busy = true;
        try {
            this.state.result = await this.orm.call(
                "mrp.simulator", "simulate", [Number(this.state.productId), qty]);
        } finally {
            this.state.busy = false;
        }
    }
}

registry.category("actions").add("mrp_dashboard.simulator", MrpSimulator);
