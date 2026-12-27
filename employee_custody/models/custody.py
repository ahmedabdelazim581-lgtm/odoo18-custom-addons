from odoo import _, api, fields, models
from odoo.exceptions import UserError

TYPES = [("custody", "عهدة"), ("shortage", "نواقص"), ("gift", "هدية")]
STATES = [("draft", "Draft"), ("waiting", "Waiting Delivery"), ("open", "Not Returned"),
          ("partial", "Partially Returned"), ("done", "Returned"), ("gift", "Gift Delivered"),
          ("cancel", "Cancelled")]


class StockMove(models.Model):
    _inherit = "stock.move"

    custody_line_id = fields.Many2one("employee.custody.line", index=True)
    warehouse_free_qty = fields.Float("Free To Use", compute="_compute_warehouse_free_qty")

    @api.depends("product_id", "state", "quantity", "picking_type_id")
    def _compute_warehouse_free_qty(self):
        for move in self:
            stock = move.picking_type_id.warehouse_id.lot_stock_id
            move.warehouse_free_qty = move.product_id.with_context(location=stock.id).free_qty if stock else 0


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    custody_ids = fields.One2many("employee.custody", "employee_id", groups="hr.group_hr_user")


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _custody(self):
        origin = self.move_ids.origin_returned_move_id.custody_line_id.custody_id
        scraps = self.env["stock.scrap"].sudo().search([("picking_id", "in", self.ids)])
        return origin | scraps.custody_line_id.custody_id | self.env["employee.custody"].search(
            [("picking_id", "in", self.ids)])

    def button_validate(self):
        result = super().button_validate()
        self._custody()._check_balance()
        return result


class StockScrap(models.Model):
    _inherit = "stock.scrap"

    custody_line_id = fields.Many2one("employee.custody.line", index=True, copy=False)

    def do_scrap(self):
        for scrap in self:
            custody = scrap.picking_id._custody()
            if len(custody) == 1 and custody.picking_id.state == "done" \
                    and scrap.location_id == custody.picking_id.location_dest_id:
                scrap.custody_line_id = custody.line_ids.filtered(lambda l: l.product_id == scrap.product_id)[:1]
        result = super().do_scrap()
        for custody in self.custody_line_id.custody_id:
            custody._check_balance()
            custody._sync_pending()
        return result


class Custody(models.Model):
    _name = "employee.custody"
    _description = "Employee Custody"
    _order = "id desc"

    name = fields.Char(default="New", readonly=True, copy=False)
    employee_id = fields.Many2one("hr.employee", required=True)
    type = fields.Selection(TYPES, required=True, default="custody")
    customer_id = fields.Many2one("res.partner", "Customer")
    date = fields.Date(default=fields.Date.context_today, required=True)
    warehouse_id = fields.Many2one(
        "stock.warehouse", required=True,
        default=lambda s: s.env["stock.warehouse"].search([("company_id", "=", s.env.company.id)], limit=1))
    company_id = fields.Many2one(related="warehouse_id.company_id", store=True)
    line_ids = fields.One2many("employee.custody.line", "custody_id", copy=True)
    picking_id = fields.Many2one("stock.picking", "Delivery", readonly=True, copy=False)
    cancelled = fields.Boolean(copy=False)
    active = fields.Boolean(default=True)
    state = fields.Selection(STATES, "Status", compute="_compute_state", store=True)
    note = fields.Text()
    return_line_ids = fields.One2many("employee.custody.line", "custody_id", string="Delivered Items")
    transfer_count = fields.Integer(compute="_compute_counts")
    scrap_count = fields.Integer(compute="_compute_counts")
    open_return_count = fields.Integer(compute="_compute_counts")
    employee_image = fields.Image(related="employee_id.image_128")
    amount_total = fields.Float("Total Value", compute="_compute_amount")

    @api.depends("line_ids.subtotal")
    def _compute_amount(self):
        for rec in self:
            rec.amount_total = sum(rec.line_ids.mapped("subtotal"))

    def _pickings(self):
        self.ensure_one()
        return (self.picking_id | self.line_ids.move_ids.returned_move_ids.picking_id
                | self.line_ids.scrap_ids.picking_id).filtered(
            lambda p: p.state != "cancel")

    def _scrap_moves(self):
        moves = self.line_ids.scrap_ids.move_ids.filtered(lambda m: m.state == "done")
        returned = self.line_ids.move_ids.returned_move_ids.filtered(
            lambda m: m.state == "done" and m.location_dest_id.scrap_location)
        return moves | returned

    def _check_balance(self):
        for rec in self:
            for line in rec.line_ids:
                if line.pending_qty < -0.001:
                    raise UserError(_("%s: more would come back than was delivered.", line.product_id.display_name))

    def action_transfers(self):
        return {"type": "ir.actions.act_window", "name": _("Transfers"), "res_model": "stock.picking",
                "domain": [("id", "in", self._pickings().ids)], "views": [(False, "list"), (False, "form")]}

    def action_scraps(self):
        return {"type": "ir.actions.act_window", "name": _("Scrapped"), "res_model": "stock.move",
                "domain": [("id", "in", self._scrap_moves().ids)], "views": [(False, "list"), (False, "form")]}

    def _open_returns(self):
        moves = self.line_ids.move_ids.returned_move_ids
        return moves.filtered(lambda m: m.state not in ("done", "cancel")).picking_id

    @api.depends("line_ids.scrap_ids.state", "picking_id.move_ids.state",
                 "line_ids.move_ids.returned_move_ids.state")
    def _compute_counts(self):
        for rec in self:
            rec.transfer_count = len(rec._pickings())
            rec.scrap_count = len(rec._scrap_moves())
            rec.open_return_count = len(rec._open_returns())

    def _make_return(self, quantities, target=None):
        """One return transfer, ready but not validated, for {line: quantity}."""
        out = self.picking_id
        kind = out.picking_type_id.return_picking_type_id or self.warehouse_id.in_type_id
        dest = target or out.location_id
        picking = self.env["stock.picking"].create({
            "picking_type_id": kind.id, "partner_id": out.partner_id.id,
            "origin": _("Return of %s", self.name),
            "location_id": out.location_dest_id.id, "location_dest_id": dest.id})
        for line, qty in quantities.items():
            original = line.move_ids.filtered(
                lambda m: not m.origin_returned_move_id and m.state == "done")[:1]
            self.env["stock.move"].create({
                "name": line.product_id.display_name, "product_id": line.product_id.id,
                "product_uom_qty": qty, "product_uom": line.product_id.uom_id.id,
                "location_id": out.location_dest_id.id, "location_dest_id": dest.id,
                "picking_id": picking.id, "origin_returned_move_id": original.id})
        picking.action_confirm()
        picking.action_assign()
        return picking

    def _sync_pending(self, taking=None):
        """Shrink the waiting return in place, so nothing is left cancelled."""
        for rec in self:
            pickings = rec._open_returns()
            for line in rec.line_ids:
                want = max(line.pending_qty - (taking or {}).get(line, 0), 0)
                moves = pickings.move_ids.filtered(
                    lambda m: m.state not in ("done", "cancel") and not m.scrap_id
                    and m.origin_returned_move_id.custody_line_id == line)
                for move in moves:
                    keep = min(move.product_uom_qty, want)
                    want -= keep
                    if keep <= 0:
                        move.sudo()._action_cancel()
                        move.sudo().unlink()
                    elif keep < move.product_uom_qty:
                        move._do_unreserve()
                        move.product_uom_qty = keep
                        move._action_assign()
            pickings.filtered(lambda p: not p.move_ids).sudo().unlink()

    def action_pending_return(self):
        for rec in self:
            rest = {l: l.pending_qty for l in rec.line_ids if l.pending_qty > 0}
            if rest and not rec._open_returns():
                rec._make_return(rest)
        return True
    products = fields.Char("Products", compute="_compute_products", store=True)
    pending_products = fields.Char("Still With Employee", compute="_compute_pending_products", store=True)

    @api.depends("line_ids.pending_qty", "line_ids.product_id")
    def _compute_pending_products(self):
        for rec in self:
            rec.pending_products = ", ".join(
                "%s x %g" % (l.product_id.display_name, l.pending_qty)
                for l in rec.line_ids if l.pending_qty > 0)

    @api.depends("line_ids.product_id", "line_ids.quantity")
    def _compute_products(self):
        for rec in self:
            rec.products = ", ".join(
                "%s x %g" % (l.product_id.display_name, l.quantity) for l in rec.line_ids)

    @api.depends("type", "cancelled", "picking_id.state", "line_ids.delivered_qty", "line_ids.pending_qty")
    def _compute_state(self):
        for rec in self:
            delivered = sum(rec.line_ids.mapped("delivered_qty"))
            pending = sum(rec.line_ids.mapped("pending_qty"))
            if rec.cancelled or rec.picking_id.state == "cancel":
                rec.state = "cancel"
            elif not rec.picking_id:
                rec.state = "draft"
            elif not delivered:
                rec.state = "waiting"
            elif rec.type == "gift":
                rec.state = "gift"
            elif pending <= 0:
                rec.state = "done"
            else:
                rec.state = "partial" if pending < delivered else "open"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            rec.name = "CUS/%05d" % rec.id
        return records

    @api.ondelete(at_uninstall=False)
    def _only_drafts(self):
        if any(r.state in ("waiting", "open", "partial") for r in self):
            raise UserError(_("Items are still pending. Finish the request before deleting it."))
        if any(r.picking_id for r in self) and not self.env.user.has_group("stock.group_stock_manager"):
            raise UserError(_("Only an inventory administrator can delete a delivered request. You can archive it."))

    def action_confirm(self):
        for rec in self:
            if rec.picking_id:
                continue
            if not rec.line_ids or any(l.quantity <= 0 for l in rec.line_ids):
                raise UserError(_("Add products with a quantity above zero."))
            kind = rec.warehouse_id.out_type_id
            source = kind.default_location_src_id
            if len(rec.line_ids.product_id) != len(rec.line_ids):
                raise UserError(_("Put each product on one line only."))
            dest = self.env.ref("stock.stock_location_customers")
            if rec.type != "gift":
                view = rec.warehouse_id.view_location_id
                Location = self.env["stock.location"].sudo()
                dest = Location.search([("location_id", "=", view.id), ("name", "=", "Maintenance")], limit=1) \
                    or Location.create({"name": "Maintenance", "location_id": view.id, "usage": "internal",
                                        "company_id": rec.company_id.id})
            partner = rec.customer_id or rec.employee_id.sudo().work_contact_id
            picking = self.env["stock.picking"].create({
                "picking_type_id": kind.id, "partner_id": partner.id, "origin": rec.name,
                "location_id": source.id, "location_dest_id": dest.id,
                "move_ids": [(0, 0, {
                    "name": l.product_id.display_name, "product_id": l.product_id.id,
                    "product_uom_qty": l.quantity, "product_uom": l.product_id.uom_id.id,
                    "location_id": source.id, "location_dest_id": dest.id,
                    "custody_line_id": l.id}) for l in rec.line_ids]})
            picking.action_confirm()
            picking.action_assign()
            rec.picking_id = picking
        return True

    def action_cancel(self):
        for rec in self:
            if rec.picking_id.state == "done":
                raise UserError(_("Already delivered. Register a return instead."))
            rec.picking_id.action_cancel()
            rec.cancelled = True
        return True

    def action_return(self):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.return_now or l.scrap_now)
        if not lines:
            raise UserError(_("Enter the quantity in Return Now or Scrap Now first."))
        for line in lines:
            if line.return_now < 0 or line.scrap_now < 0 or line.return_now + line.scrap_now > line.pending_qty:
                raise UserError(_("%s: the quantity is more than what is pending.", line.product_id.display_name))
        scrap = self.env["stock.location"].search(
            [("scrap_location", "=", True), ("company_id", "=", self.company_id.id)], limit=1)
        self._sync_pending({l: l.return_now + l.scrap_now for l in lines})
        for field, target in (("return_now", None), ("scrap_now", scrap)):
            todo = lines.filtered(field)
            if not todo:
                continue
            picking = self._make_return({l: l[field] for l in todo}, target)
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            if picking.button_validate() is not True:
                raise UserError(_("This product needs more details. Use Return on the delivery."))
        lines.write({"return_now": 0, "scrap_now": 0})
        return self.action_pending_return()


class CustodyLine(models.Model):
    _name = "employee.custody.line"
    _description = "Employee Custody Line"

    custody_id = fields.Many2one("employee.custody", required=True, ondelete="cascade")
    employee_id = fields.Many2one(related="custody_id.employee_id", store=True)
    type = fields.Selection(related="custody_id.type", store=True)
    date = fields.Date(related="custody_id.date", store=True)
    product_id = fields.Many2one("product.product", required=True, domain=[("type", "=", "consu")])
    quantity = fields.Float(default=1)
    move_ids = fields.One2many("stock.move", "custody_line_id")
    scrap_ids = fields.One2many("stock.scrap", "custody_line_id")
    delivered_qty = fields.Float("Delivered", compute="_compute_qty", store=True)
    returned_qty = fields.Float("Returned", compute="_compute_qty", store=True)
    scrapped_qty = fields.Float("Scrapped", compute="_compute_qty", store=True)
    pending_qty = fields.Float("Pending", compute="_compute_qty", store=True)
    price_unit = fields.Float("Unit Price", compute="_compute_price", store=True)
    subtotal = fields.Float("Total", compute="_compute_subtotal", store=True)
    free_qty = fields.Float("Free To Use", compute="_compute_free_qty")
    return_now = fields.Float(copy=False)
    scrap_now = fields.Float(copy=False)

    @api.depends("product_id", "custody_id.warehouse_id", "move_ids.state")
    def _compute_free_qty(self):
        for line in self:
            stock = line.custody_id.warehouse_id.lot_stock_id
            line.free_qty = line.product_id.with_context(location=stock.id).free_qty if stock else 0

    @api.depends("product_id")
    def _compute_price(self):
        for line in self:
            line.price_unit = line.product_id.lst_price

    @api.depends("price_unit", "quantity")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.price_unit * line.quantity

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if any(l.custody_id.picking_id for l in lines):
            raise UserError(_("The delivery already exists. Create a new request for more items."))
        return lines

    @api.ondelete(at_uninstall=False)
    def _keep_delivered(self):
        if any(l.custody_id.picking_id for l in self):
            raise UserError(_("Delivered items cannot be removed."))

    @api.depends("type", "move_ids.state", "move_ids.quantity",
                 "move_ids.returned_move_ids.state", "move_ids.returned_move_ids.quantity",
                 "scrap_ids.state", "scrap_ids.move_ids.state")
    def _compute_qty(self):
        for line in self:
            def total(moves):
                return sum(m.product_uom._compute_quantity(m.quantity, m.product_id.uom_id)
                           for m in moves if m.state == "done")
            out = line.move_ids.filtered(lambda m: not m.origin_returned_move_id)
            back = out.returned_move_ids
            line.delivered_qty = total(out)
            line.scrapped_qty = total(back.filtered("location_dest_id.scrap_location")
                                      | line.scrap_ids.move_ids)
            line.returned_qty = total(back.filtered(lambda m: not m.location_dest_id.scrap_location))
            line.pending_qty = 0 if line.type == "gift" else line.delivered_qty - line.returned_qty - line.scrapped_qty
