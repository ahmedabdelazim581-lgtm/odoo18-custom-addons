from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    need_mo_id = fields.Many2one("mrp.production", "Needed for MO", copy=False, index=True)


class MoPurchaseNeed(models.TransientModel):
    _name = "mo.purchase.need"
    _description = "Manufacturing Purchase Needs"
    _order = "delivery_date, mo_name, id"

    mo_id = fields.Many2one("mrp.production")
    company_id = fields.Many2one("res.company")
    mo_name = fields.Char("Manufacturing Order")
    sale_name = fields.Char("Sales Order")
    customer = fields.Char("Customer")
    delivery_date = fields.Date("Customer Delivery Date")
    finished_product = fields.Char("Product to Manufacture")
    component_id = fields.Many2one("product.product", "Missing Component")
    uom_id = fields.Many2one("uom.uom", "Unit")
    required_qty = fields.Float("Required")
    missing_qty = fields.Float("Missing")
    on_order_qty = fields.Float("On Order")
    to_buy_qty = fields.Float("To Buy")
    vendor_id = fields.Many2one("res.partner", "Vendor")
    rfq_names = fields.Char("RFQ / PO")
    late = fields.Boolean("Delay Risk")

    def _check_buyer(self):
        if not self.env.user.has_group("purchase.group_purchase_user"):
            raise AccessError(_("Only purchase users can use this screen."))

    def _sale_of(self, mo):
        group = mo.procurement_group_id
        sale = group.sale_id | group.mrp_production_ids.move_dest_ids.group_id.sale_id
        origin, seen = mo.origin, set()
        while not sale and origin and origin not in seen:
            seen.add(origin)
            domain = [("name", "=", origin), ("company_id", "=", mo.company_id.id)]
            sale = self.env["sale.order"].sudo().search(domain, limit=1)
            origin = self.env["mrp.production"].sudo().search(domain, limit=1).origin
        return sale[:1]

    def _rows(self):
        self._check_buyer()
        orders = self.env["mrp.production"].sudo().search([
            ("state", "in", ["confirmed", "progress"]),
            ("company_id", "in", self.env.companies.ids)], order="date_start, id")
        stock, pool, rows = {}, {}, []
        today = fields.Date.context_today(self)
        for mo in orders:
            sale = self._sale_of(mo)
            moves = mo.move_raw_ids.filtered(lambda m: m.state not in ("done", "cancel"))
            for product in moves.product_id:
                product = product.with_company(mo.company_id)
                mine = moves.filtered(lambda m: m.product_id == product)
                required = sum(mine.mapped("product_qty"))
                reserved = sum(m.product_uom._compute_quantity(m.quantity, product.uom_id) for m in mine)
                key = (product.id, mo.company_id.id)
                lines = self.env["purchase.order.line"].sudo().search([
                    ("product_id", "=", product.id), ("company_id", "=", mo.company_id.id),
                    ("state", "!=", "cancel")])

                def left(found):
                    return sum(l.product_uom._compute_quantity(
                        max(l.product_qty - l.qty_received, 0), product.uom_id) for l in found)

                if key not in stock:
                    stock[key] = max(product.free_qty, 0)
                    pool[key] = left(lines.filtered(lambda l: not l.need_mo_id))
                missing = max(required - reserved, 0)
                used = min(stock[key], missing)
                stock[key] -= used
                missing -= used
                if missing <= 0.001:
                    continue
                tagged = lines.filtered(lambda l: l.need_mo_id == mo)
                own = min(left(tagged), missing)
                extra = min(pool[key], missing - own)
                pool[key] -= extra
                if not sale:
                    continue
                seller = product.seller_ids.filtered(
                    lambda s: not s.company_id or s.company_id == mo.company_id)[:1]
                date = sale.commitment_date or sale.expected_date
                date = fields.Datetime.context_timestamp(self, date).date() if date else False
                to_buy = missing - own - extra
                refs = tagged.order_id if own else lines.order_id.filtered(lambda o: o.state != "done") if extra else tagged.order_id
                rows.append({
                    "mo_id": mo.id, "company_id": mo.company_id.id, "mo_name": mo.name,
                    "sale_name": sale.name, "customer": sale.partner_id.display_name,
                    "delivery_date": date, "finished_product": mo.product_id.display_name,
                    "component_id": product.id, "uom_id": product.uom_id.id,
                    "required_qty": required, "missing_qty": missing,
                    "on_order_qty": own + extra, "to_buy_qty": to_buy,
                    "vendor_id": seller.partner_id.id, "rfq_names": ", ".join(refs.mapped("name")),
                    "late": bool(date) and to_buy > 0.001 and today + timedelta(days=seller.delay) > date,
                })
        return rows

    @api.model
    def action_open(self):
        self.search([("create_uid", "=", self.env.uid)]).unlink()
        self.create(self._rows())
        return {
            "type": "ir.actions.act_window", "name": _("Manufacturing Needs"),
            "res_model": self._name, "view_mode": "list", "target": "main",
            "views": [(self.env.ref("mo_purchase_needs.need_list").id, "list")],
            "domain": [("create_uid", "=", self.env.uid)],
        }

    def action_refresh(self):
        return self.action_open()

    def action_create_rfq(self):
        self._check_buyer()
        # A second click waits here, then sees the lines the first one created
        self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext('mo.purchase.need'))")
        fresh = {(r["mo_id"], r["component_id"]): r for r in self._rows()}
        groups = {}
        for need in self:
            row = fresh.get((need.mo_id.id, need.component_id.id))
            if row and row["to_buy_qty"] > 0.001 and need.vendor_id:
                groups.setdefault((need.vendor_id, need.company_id), []).append((need, row))
        if not groups:
            raise UserError(_("Nothing to order. The selected lines are already on order or have no vendor."))
        for (vendor, company), items in groups.items():
            Order = self.env["purchase.order"].with_company(company)
            order = Order.search([("partner_id", "=", vendor.id), ("company_id", "=", company.id),
                                  ("state", "=", "draft")], limit=1)
            if not order:
                order = Order.create({"partner_id": vendor.id, "company_id": company.id})
            origins = set(filter(None, (order.origin or "").split(", ")))
            for need, row in items:
                product, qty = need.component_id, row["to_buy_qty"]
                line = order.order_line.filtered(
                    lambda l: l.product_id == product and l.need_mo_id.id == need.mo_id.id)[:1]
                if line:
                    line.product_qty += product.uom_id._compute_quantity(qty, line.product_uom)
                else:
                    self.env["purchase.order.line"].with_company(company).create({
                        "order_id": order.id, "product_id": product.id, "product_qty": qty,
                        "product_uom": product.uom_id.id, "need_mo_id": need.mo_id.id})
                origins |= {need.sale_name, need.mo_name}
            order.origin = ", ".join(sorted(origins))
        return self.action_open()
