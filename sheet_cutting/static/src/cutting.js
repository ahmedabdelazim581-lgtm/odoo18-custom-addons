/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class SheetCutting extends Component {
    static template = "sheet_cutting.Main";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.state = useState({ jobs: [], input: {}, busy: false });
        this.labels = {
            waiting: ["Waiting to go out", "text-bg-warning"],
            out: ["At the shop", "text-bg-primary"],
            late: ["Late", "text-bg-danger"],
            setup: ["Check resupply setup", "text-bg-secondary"],
        };
        onWillStart(() => this.load());
    }

    async load() {
        const jobs = await this.orm.call("sheet.cutting", "get_jobs", []);
        this.state.input = Object.fromEntries(jobs.map((j) => [j.id, { qty: j.qty, reason: "" }]));
        this.state.jobs = jobs;
    }

    async run(method, args) {
        this.state.busy = true;
        try {
            await this.orm.call("sheet.cutting", method, args);
            await this.load();
        } finally {
            this.state.busy = false;
        }
    }

    receive(id) {
        const { qty, reason } = this.state.input[id];
        return this.run("receive", [id, Number(qty), reason.trim()]);
    }
}

registry.category("actions").add("sheet_cutting.main", SheetCutting);
