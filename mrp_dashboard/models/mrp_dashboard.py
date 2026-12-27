from odoo import api, models


class MrpDashboard(models.AbstractModel):
    _name = "mrp.dashboard"
    _description = "Manufacturing Dashboard"

    @api.model
    def get_data(self):
        return {
            "orders": self._open_orders(),
            "scrap": self._top_scrap(),
            "components": self._top_components(),
        }

    def _open_orders(self):
        orders = self.env["mrp.production"].search(
            [("state", "in", ["confirmed", "progress", "to_close"])]
        )
        result = []
        for mo in orders:
            # Progress = the highest of work orders, produced quantity, consumed components
            work_orders = mo.workorder_ids.filtered(lambda w: w.state != "cancel")
            by_work = sum(
                1 if w.state == "done"
                else min(w.duration / w.duration_expected, 0.95) if w.duration_expected
                else 0
                for w in work_orders
            ) / len(work_orders) if work_orders else 0
            by_qty = mo.qty_producing / mo.product_qty if mo.product_qty else 0
            moves = mo.move_raw_ids.filtered(lambda m: m.state != "cancel" and m.product_uom_qty)
            by_parts = sum(
                min(m.quantity / m.product_uom_qty, 1) if m.picked else 0
                for m in moves
            ) / len(moves) if moves else 0
            progress = 100 if mo.state == "to_close" else round(min(max(by_work, by_qty, by_parts), 1) * 100)
            result.append({
                "id": mo.id,
                "name": mo.name,
                "product": mo.product_id.display_name,
                "qty": mo.product_qty,
                "progress": progress,
            })
        return sorted(result, key=lambda o: o["progress"], reverse=True)

    def _top_scrap(self):
        groups = self.env["stock.scrap"]._read_group(
            [("state", "=", "done")], ["product_id"], ["scrap_qty:sum"]
        )
        groups.sort(key=lambda g: g[1], reverse=True)
        return [{
            "id": product.id,
            "product": product.display_name,
            "qty": round(qty, 2),
            # Main vendor = first vendor on the product's Purchase tab
            "vendor": product.seller_ids[:1].partner_id.display_name or "No vendor set",
        } for product, qty in groups[:10]]

    def _top_components(self):
        groups = self.env["stock.move"]._read_group(
            [("raw_material_production_id", "!=", False), ("state", "!=", "cancel")],
            ["product_id"],
            ["product_qty:sum", "raw_material_production_id:count_distinct"],
        )
        groups.sort(key=lambda g: (g[2], g[1]), reverse=True)
        return [{
            "id": product.id,
            "product": product.display_name,
            "qty": round(qty, 2),
            "orders": count,
        } for product, qty, count in groups[:10]]
