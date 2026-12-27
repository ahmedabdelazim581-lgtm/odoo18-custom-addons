from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class SheetCutting(models.AbstractModel):
    _name = "sheet.cutting"
    _description = "Sheet Cutting Screen"

    def _check_user(self):
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("Only inventory users can use this screen."))

    def _resupply(self, move):
        productions = move.sudo().move_orig_ids.production_id
        pickings = productions.move_raw_ids.move_orig_ids.picking_id
        return pickings.filtered(lambda p: p.state != "cancel")

    @api.model
    def get_jobs(self):
        self._check_user()
        moves = self.env["stock.move"].sudo().search([
            ("is_subcontract", "=", True),
            ("state", "not in", ["draft", "done", "cancel"]),
            ("company_id", "in", self.env.companies.ids),
        ], order="date")
        jobs = []
        for move in moves:
            pickings = self._resupply(move)
            waiting = pickings.filtered(lambda p: p.state != "done")
            sent = pickings.mapped("date_done")
            if not pickings:
                status = "setup"
            elif waiting:
                status = "waiting"
            else:
                status = "late" if move.date < fields.Datetime.now() else "out"
            line = move.purchase_line_id
            jobs.append({
                "id": move.id,
                "order": line.order_id.name or move.picking_id.name,
                "shop": move.picking_id.partner_id.display_name,
                "warehouse": move.picking_type_id.warehouse_id.name,
                "product": move.product_id.display_name,
                "qty": move.product_uom_qty,
                "sheets": [{
                    "id": m.id,
                    "name": m.product_id.display_name,
                    "qty": m.product_uom_qty,
                    "uom": m.product_uom.name,
                } for m in pickings.move_ids if m.state != "cancel"],
                "cost": "%.2f %s" % (line.price_unit * move.product_uom_qty, line.currency_id.name) if line else "-",
                "status": status,
                "days": (fields.Datetime.now() - max(d for d in sent if d)).days if any(sent) and not waiting else 0,
            })
        return jobs

    def _validate(self, picking):
        if picking.with_context(skip_backorder=True).button_validate() is not True:
            raise UserError(_("Odoo needs more details. Please open transfer %s.", picking.name))

    @api.model
    def send_out(self, move_id):
        self._check_user()
        move = self.env["stock.move"].browse(move_id).exists()
        pickings = self.env["stock.picking"].browse(self._resupply(move).ids)
        for picking in pickings.filtered(lambda p: p.state != "done"):
            picking.action_assign()
            for line in picking.move_ids.filtered(lambda m: m.state != "cancel"):
                if line.quantity < line.product_uom_qty:
                    raise UserError(_("Not enough stock of %s.", line.product_id.display_name))
                line.picked = True
            self._validate(picking)
        return True

    @api.model
    def receive(self, move_id, qty, reason):
        self._check_user()
        move = self.env["stock.move"].browse(move_id).exists()
        if not move or move.state in ("done", "cancel"):
            raise UserError(_("This job is already closed. Refresh the screen."))
        if any(p.state != "done" for p in self._resupply(move)):
            raise UserError(_("Send the sheets out first."))
        if not 0 < qty <= move.product_uom_qty:
            raise UserError(_("Enter a quantity between 1 and %s.", move.product_uom_qty))
        if qty < move.product_uom_qty:
            if not reason:
                raise UserError(_("Please write why fewer pieces came back."))
            move.picking_id.message_post(body=_(
                "%(product)s: received %(qty)s. Reason: %(reason)s",
                product=move.product_id.display_name, qty=qty, reason=reason))
        move.quantity = qty
        move.picked = True
        self._validate(move.picking_id)
        return True
