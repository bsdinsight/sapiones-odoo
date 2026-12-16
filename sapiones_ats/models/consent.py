# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ConsentText(models.Model):
    """Văn bản đồng ý xử lý dữ liệu cá nhân hiển thị trên form ứng tuyển.

    Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15 + NĐ 356/2025 (hiệu lực 01/01/2026):
    đồng ý phải rõ ràng, không đánh dấu sẵn, chứng minh được → lưu phiên bản văn bản
    mà từng ứng viên đã đồng ý + thời điểm + IP. Văn bản đang dùng không sửa trực tiếp.
    """
    _name = 'sapiones.consent.text'
    _description = 'Văn bản đồng ý xử lý dữ liệu cá nhân'
    _order = 'state, version desc, id desc'
    _inherit = ['mail.thread']

    name = fields.Char(string='Tên', required=True, default='Đồng ý xử lý dữ liệu cá nhân ứng viên')
    version = fields.Integer(string='Phiên bản', default=1, readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Nháp'),
        ('active', 'Đang dùng'),
        ('archived', 'Đã thay thế'),
    ], string='Trạng thái', default='draft', readonly=True, copy=False, tracking=True)
    body = fields.Html(string='Nội dung đồng ý xử lý dữ liệu', required=True, sanitize=True)
    ai_body = fields.Html(string='Nội dung đồng ý cho AI đọc CV', sanitize=True,
        help='Đồng ý riêng, tách khỏi đồng ý chung. Để trống nếu không dùng AI đọc CV.')
    ai_required = fields.Boolean(string='Bắt buộc đồng ý AI', default=True,
        help='Bật: ứng viên phải đồng ý cho AI đọc CV mới nộp được hồ sơ.')
    retention_days = fields.Integer(string='Thời hạn lưu hồ sơ không trúng tuyển (ngày)', default=180,
        help='Hết hạn → hệ thống tự ẩn danh dữ liệu cá nhân và xoá CV của ứng viên không trúng tuyển.')
    date_active = fields.Datetime(string='Đưa vào dùng lúc', readonly=True, copy=False)
    candidate_count = fields.Integer(compute='_compute_candidate_count', string='Số ứng viên đã đồng ý')

    @api.depends('name', 'version')
    def _compute_display_name(self):
        for c in self:
            c.display_name = '%s (v%s)' % (c.name or '', c.version)

    def _compute_candidate_count(self):
        data = self.env['sapiones.candidate'].with_context(active_test=False)._read_group(
            [('consent_id', 'in', self.ids)], ['consent_id'], ['__count'])
        counts = {c.id: n for c, n in data}
        for c in self:
            c.candidate_count = counts.get(c.id, 0)

    @api.model
    def _get_active(self):
        return self.search([('state', '=', 'active')], limit=1)

    def write(self, vals):
        locked = {'body', 'ai_body', 'ai_required'}
        if locked & set(vals) and any(c.state != 'draft' for c in self):
            raise UserError(_('Văn bản đồng ý đã đưa vào dùng không sửa trực tiếp được — ứng viên đã đồng ý '
                              'theo đúng câu chữ này. Bấm "Tạo phiên bản mới".'))
        return super().write(vals)

    def unlink(self):
        if any(c.state != 'draft' or c.candidate_count for c in self):
            raise UserError(_('Không xoá được văn bản đồng ý đã dùng — đây là bằng chứng đồng ý của ứng viên.'))
        return super().unlink()

    def action_activate(self):
        self.ensure_one()
        self.search([('state', '=', 'active'), ('id', '!=', self.id)]).write({'state': 'archived'})
        self.write({'state': 'active', 'date_active': fields.Datetime.now()})
        return True

    def action_new_version(self):
        self.ensure_one()
        last = self.search([], order='version desc', limit=1)
        new = self.copy({'version': (last.version or self.version) + 1, 'state': 'draft'})
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id,
            'view_mode': 'form', 'target': 'current',
        }
