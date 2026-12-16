# -*- coding: utf-8 -*-
import secrets
from markupsafe import Markup, escape

from odoo import api, fields, models, _

from .candidate import IN_PROCESS


class SapionesRequisition(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    apply_token = fields.Char(string='Mã link ứng tuyển', copy=False, readonly=True, index=True,
        default=lambda self: secrets.token_urlsafe(9))
    apply_url = fields.Char(string='Link ứng tuyển', compute='_compute_apply_url')
    channel_links = fields.Html(string='Link theo kênh', compute='_compute_apply_url', sanitize=False)
    screening_set_id = fields.Many2one('sapiones.screening.set', string='Bộ câu hỏi sàng lọc',
        domain=[('state', '=', 'active')],
        help='Để trống = dùng bộ câu hỏi đang dùng chung của công ty.')
    job_description = fields.Html(string='Mô tả công việc (hiển thị trên form)')
    work_location = fields.Char(string='Nơi làm việc')
    accepting = fields.Boolean(string='Đang nhận hồ sơ', compute='_compute_accepting')

    @api.depends('state')
    def _compute_accepting(self):
        for r in self:
            r.accepting = r.state == 'approved'

    @api.depends('apply_token')
    def _compute_apply_url(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        channels = self.env['sapiones.apply.channel'].sudo().search([])
        for r in self:
            if not r.apply_token:
                r.apply_url = r.channel_links = False
                continue
            url = '%s/ung-tuyen/%s' % (base, r.apply_token)
            r.apply_url = url
            rows = ''.join(
                '<tr><td class="pe-3"><b>%s</b></td><td><code>%s?src=%s</code></td></tr>'
                % (escape(ch.name), escape(url), escape(ch.code)) for ch in channels)
            r.channel_links = Markup('<table class="table table-sm mb-0">%s</table>' % rows)

    def action_regenerate_token(self):
        for r in self:
            r.apply_token = secrets.token_urlsafe(9)

    def action_open_apply_form(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.apply_url, 'target': 'new'}

    def action_close(self):
        """Đóng tin: ứng viên còn đang trong quy trình → Tạm dừng (kèm email báo)."""
        res = super().action_close()
        for r in self:
            pending = r.candidate_ids.filtered(lambda c: c.ats_status in IN_PROCESS)
            if pending:
                pending._set_status('on_hold', note=_('Tin tuyển dụng đã đóng'))
        return res
