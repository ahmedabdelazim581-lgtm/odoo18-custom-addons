from datetime import timedelta

from odoo import api, fields, models


class MrpSimulator(models.AbstractModel):
    _name = "mrp.simulator"
    _description = "Order Simulator (read only)"

    @api.model
    def get_products(self):
        boms = self.env["mrp.bom"].search([])
        products = boms.product_id | boms.filtered(
            lambda b: not b.product_id).product_tmpl_id.product_variant_ids
        return [{"id": p.id, "name": p.display_name} for p in products.sorted("display_name")]

    def _find_bom(self, product):
        return self.env["mrp.bom"]._bom_find(product)[product]

    def _explode(self, product, qty, stock, needs, path=()):
        """Walk all BoM levels, consuming free stock before building or buying."""
        bom = self._find_bom(product)
        base = bom.product_uom_id._compute_quantity(bom.product_qty, product.uom_id)
        for line in bom.bom_line_ids:
            if line._skip_bom_line(product):
                continue
            part = line.product_id
            need = line.product_uom_id._compute_quantity(
                line.product_qty, part.uom_id, round=False) * qty / base
            stock.setdefault(part, max(part.free_qty, 0))
            used = min(stock[part], need)
            stock[part] -= used
            row = needs.setdefault(part, {"required": 0, "stock": 0, "short": 0})
            row["required"] += need
            row["stock"] += used
            missing = need - used
            if missing <= 1e-6:
                continue
            if part not in path and self._find_bom(part):
                self._explode(part, missing, stock, needs, path + (product,))
            else:
                row["short"] += missing

    def _needs(self, product, qty):
        needs = {}
        self._explode(product, qty, {}, needs)
        return needs

    def _feasible(self, product, qty):
        return not any(r["short"] > 1e-6 for r in self._needs(product, qty).values())

    def _max_buildable(self, product):
        low, high = 0, 1
        while high < 1000000 and self._feasible(product, high):
            low, high = high, high * 2
        while high - low > 1:
            mid = (low + high) // 2
            low, high = (mid, high) if self._feasible(product, mid) else (low, mid)
        return low

    @api.model
    def simulate(self, product_id, qty):
        product = self.env["product.product"].browse(product_id)
        needs = self._needs(product, qty) if self._find_bom(product) else {}
        if not needs:
            return {"error": "This product has no Bill of Materials with components."}
        lines, delays = [], []
        for part, row in needs.items():
            seller = part.seller_ids[:1]
            short = row["short"]
            if short > 1e-6 and seller:
                delays.append(seller.delay)
            lines.append({
                "id": part.id,
                "name": part.display_name,
                "uom": part.uom_id.name,
                "required": round(row["required"], 2),
                "stock": round(row["stock"], 2),
                "short": round(short, 2),
                "coverage": round((1 - short / row["required"]) * 100) if row["required"] else 100,
                "vendor": seller.partner_id.display_name or "No vendor set",
                "delay": seller.delay if seller else None,
            })
        lines.sort(key=lambda l: l["coverage"])
        missing = [l for l in lines if l["short"] > 0]
        unknown = any(l["delay"] is None for l in missing)
        arrival = fields.Date.context_today(self) + timedelta(days=max(delays, default=0))
        return {
            "qty": qty,
            "max_qty": self._max_buildable(product),
            "missing": len(missing),
            "arrival": "Unknown" if unknown else str(arrival) if missing else "Ready now",
            "lines": lines,
        }
