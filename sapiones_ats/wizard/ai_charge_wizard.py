# -*- coding: utf-8 -*-
"""Báo phí trước khi mời phỏng vấn AI (giải pháp phỏng vấn AI, bước 5): hết lượt miễn phí thì HR xác nhận trừ credit."""
from odoo import fields, models, _


class AiChargeConfirm(models.TransientModel):
    _name = 'sapiones.ai.charge.confirm'
    _description = 'Xác nhận trừ credit AI'

    message = fields.Text(readonly=True)
    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    method = fields.Char(required=True)

    def action_confirm(self):
        self.ensure_one()
        assert self.method in ('action_send_prescreen', 'action_schedule_prescreen')
        return getattr(self.candidate_ids.with_context(ai_charge_ok=True), self.method)()
