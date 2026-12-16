# -*- coding: utf-8 -*-
from odoo import fields, models, _
from odoo.exceptions import UserError


class CandidateRejectWizard(models.TransientModel):
    _name = 'sapiones.candidate.reject.wizard'
    _description = 'Loại ứng viên (bắt buộc lý do)'

    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    reason_id = fields.Many2one('sapiones.reject.reason', string='Lý do', required=True,
        domain=[('stage', 'in', ('screening', 'any'))])
    note = fields.Text(string='Ghi chú')

    def action_confirm(self):
        for c in self.candidate_ids:
            if c.ats_status not in ('submitted', 'hr_review'):
                raise UserError(_('"%s" không ở bước sàng lọc nên không loại ở đây được.') % c.name)
        self.candidate_ids.write({'reject_reason_id': self.reason_id.id, 'reject_note': self.note})
        for c in self.candidate_ids:
            c._set_status('screen_failed', note=_('HR loại: %s') % self.reason_id.name)
        return {'type': 'ir.actions.act_window_close'}
