from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.tools import clean_context


def open_purchase(orders):
    orders.check_access("read")
    result = {"type": "ir.actions.act_window", "name": _("Purchase Orders"), "res_model": "purchase.order", "view_mode": "list,form", "domain": [("id", "in", orders.ids)], "context": {"create": False}}
    if len(orders) == 1:
        result.update({"view_mode": "form", "res_id": orders.id})
    return result


class AccountMove(models.Model):
    _inherit = "account.move"

    sm_bill_purchase_id = fields.Many2one("purchase.order", string="Generated Purchase Order", readonly=True, copy=False, check_company=True, ondelete="set null")

    def action_sm_create_purchase_from_bill(self):
        self.ensure_one()
        if not self.env.user.has_group("purchase.group_purchase_user"):
            raise AccessError(_("You need Purchase access to create purchase orders."))
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM account_move WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()
        self.check_access("write")
        if self.company_id not in self.env.companies:
            raise AccessError(_("Select an invoice from your allowed companies."))
        if self.move_type not in ("out_invoice", "in_invoice") or self.state == "cancel":
            raise UserError(_("Choose a customer invoice or vendor bill that is not cancelled."))
        if self.sm_bill_purchase_id:
            return open_purchase(self.sm_bill_purchase_id)
        products = self.invoice_line_ids.filtered(lambda line: line.product_id and line.display_type not in ("line_section", "line_subsection", "line_note"))
        if not self.partner_id or not products or any(line.quantity <= 0 for line in products):
            raise UserError(_("Select a partner and invoice product lines with positive quantities."))
        with self.env.cr.savepoint():
            target = self.env["purchase.order"].with_context(clean_context(self.env.context)).with_company(self.company_id)
            order = target.create({"partner_id": self.partner_id.id, "company_id": self.company_id.id, "currency_id": self.currency_id.id, "origin": self.name if self.name != "/" else self.ref or _("Draft Invoice / Bill"), "state": "draft"})
            order.with_context(default_currency_id=self.currency_id.id).onchange_partner_id()
            order.currency_id = self.currency_id
            for source in self.invoice_line_ids:
                line_target = self.env["purchase.order.line"].with_context(clean_context(self.env.context)).with_company(self.company_id)
                if source.display_type in ("line_section", "line_subsection", "line_note"):
                    line_target.create({"order_id": order.id, "display_type": source.display_type, "name": source.name, "sequence": source.sequence, "product_qty": 0})
                elif source in products:
                    values = {"order_id": order.id, "product_id": source.product_id.id, "name": source.name, "product_qty": source.quantity, "product_uom_id": source.product_uom_id.id or source.product_id.uom_id.id, "price_unit": source.price_unit, "discount": source.discount, "sequence": source.sequence}
                    if self.move_type == "in_invoice":
                        values["tax_ids"] = [fields.Command.set(source.tax_ids.ids)]
                    line = line_target.create(values)
                    if self.move_type == "out_invoice":
                        line._compute_tax_id()
                    line.write({"name": source.name, "price_unit": source.price_unit, "discount": source.discount})
            self.sm_bill_purchase_id = order
        return open_purchase(order)

    def action_sm_open_bill_purchase(self):
        self.ensure_one()
        self.check_access("read")
        return open_purchase(self.sm_bill_purchase_id)


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    sm_bill_source_ids = fields.One2many("account.move", "sm_bill_purchase_id", string="Source Invoices / Bills", readonly=True, groups="account.group_account_invoice,account.group_account_readonly")
    sm_bill_source_count = fields.Integer(string="Source Invoice / Bill Count", compute="_compute_sm_bill_sources", groups="account.group_account_invoice,account.group_account_readonly")

    @api.depends("sm_bill_source_ids")
    def _compute_sm_bill_sources(self):
        for order in self:
            order.sm_bill_source_count = len(order.sm_bill_source_ids)

    def action_sm_open_bill_sources(self):
        self.ensure_one()
        self.check_access("read")
        self.sm_bill_source_ids.check_access("read")
        return {"type": "ir.actions.act_window", "name": _("Source Invoices / Bills"), "res_model": "account.move", "view_mode": "list,form", "domain": [("id", "in", self.sm_bill_source_ids.ids)], "context": {"create": False}}
