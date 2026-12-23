from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    product_origin = fields.Selection(
        selection=[
            ("local", "محلي"),
            ("import", "استيراد"),
        ],
        string="نوع المنتج",
    )