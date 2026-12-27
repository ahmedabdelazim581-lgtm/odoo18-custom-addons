import math
from odoo import api, fields, models
from odoo.exceptions import UserError


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    shortage_bom_count = fields.Integer(
        string="Missing Manufactured Components",
        compute="_compute_shortage_bom_details",
    )
    shortage_summary = fields.Char(
        string="Shortage Summary",
        compute="_compute_shortage_bom_details",
    )
    child_mo_count = fields.Integer(
        string="Child MOs",
        compute="_compute_child_mo_count",
    )

    def _get_manufactured_bom(self, product):
        return self.env["mrp.bom"].search(
            [
                ("product_tmpl_id", "=", product.product_tmpl_id.id),
                ("type", "=", "normal"),
            ],
            limit=1,
        )

    def _get_location_available_qty(self, product, location):
        if not location:
            return 0.0
        quants = self.env["stock.quant"]._gather(product, location)
        qty_on_hand = sum(quants.mapped("quantity"))
        qty_reserved = sum(quants.mapped("reserved_quantity"))
        return qty_on_hand - qty_reserved

    def _get_shortage_lines(self):
        self.ensure_one()
        shortages = []
        location = self.location_src_id
        for move in self.move_raw_ids.filtered(lambda m: m.state not in ("done", "cancel")):
            product = move.product_id
            available_qty = self._get_location_available_qty(product, location)
            needed_qty = move.product_uom_qty
            if available_qty < needed_qty:
                bom = self._get_manufactured_bom(product)
                if bom:
                    missing_qty = max(needed_qty - available_qty, 0.0)
                    raw_names = ", ".join(bom.bom_line_ids.mapped("product_id.display_name"))
                    shortages.append({
                        "product": product,
                        "bom": bom,
                        "missing_qty": missing_qty,
                        "raw_names": raw_names or "BoM components",
                    })
        return shortages

    @api.depends("move_raw_ids.product_uom_qty", "move_raw_ids.state", "location_src_id")
    def _compute_shortage_bom_details(self):
        for mo in self:
            shortages = mo._get_shortage_lines()
            mo.shortage_bom_count = len(shortages)
            if shortages:
                parts = [
                    f"{item['product'].display_name} (short {item['missing_qty']:.2f}, from {item['raw_names']})"
                    for item in shortages
                ]
                mo.shortage_summary = (
                    "Stock shortage detected on manufactured components: "
                    + "; ".join(parts)
                    + ". Create child Manufacturing Orders to replenish."
                )
            else:
                mo.shortage_summary = False

    def _compute_child_mo_count(self):
        for mo in self:
            mo.child_mo_count = self.search_count([("origin", "=", mo.name)])

    def action_create_shortage_mos(self):
        self.ensure_one()
        shortages = self._get_shortage_lines()
        if not shortages:
            raise UserError("No manufactured component shortages found for this Manufacturing Order.")

        created_mos = self.env["mrp.production"]
        for item in shortages:
            bom = item["bom"]
            bom_qty = bom.product_qty or 1.0
            batches = math.ceil(item["missing_qty"] / bom_qty)
            produce_qty = batches * bom_qty

            mo_vals = {
                "product_id": item["product"].id,
                "product_qty": produce_qty,
                "product_uom_id": item["product"].uom_id.id,
                "bom_id": bom.id,
                "origin": self.name,
                "location_src_id": self.location_src_id.id,
                "location_dest_id": self.location_src_id.id,
            }
            child_mo = self.create(mo_vals)
            child_mo.action_confirm()
            created_mos |= child_mo

        return {
            "type": "ir.actions.act_window",
            "name": "Replenishment Manufacturing Orders",
            "res_model": "mrp.production",
            "view_mode": "list,form",
            "domain": [("id", "in", created_mos.ids)],
        }

    def action_view_child_mos(self):
        self.ensure_one()
        child_mos = self.search([("origin", "=", self.name)])
        return {
            "type": "ir.actions.act_window",
            "name": "Child Manufacturing Orders",
            "res_model": "mrp.production",
            "view_mode": "list,form",
            "domain": [("id", "in", child_mos.ids)],
        }