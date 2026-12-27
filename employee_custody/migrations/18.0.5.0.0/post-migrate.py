from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Link scraps made earlier to their custody line."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Custody = env["employee.custody"].with_context(active_test=False)
    for scrap in env["stock.scrap"].search([("state", "=", "done"), ("picking_id", "!=", False)]):
        origin = (scrap.picking_id.origin or "").split()
        custody = scrap.picking_id._custody() or Custody.search([("name", "=", origin[-1] if origin else "")])
        if len(custody) == 1 and scrap.location_id == custody.picking_id.location_dest_id:
            line = custody.line_ids.filtered(lambda l: l.product_id == scrap.product_id)[:1]
            if line and line.pending_qty > 0:
                scrap.custody_line_id = line
                custody._sync_pending()
