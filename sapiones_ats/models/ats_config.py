# -*- coding: utf-8 -*-
import re

from odoo import api, fields, models, _
from odoo.exceptions import RedirectWarning, UserError

from .ai_client import NEED_CONNECT, NEED_CREDIT, AiError, ai_available, quota

DEFAULT_PROHIBITED = 'tôn giáo, dân tộc, tình trạng hôn nhân, kết hôn, mang thai, có thai, sinh con, con nhỏ, chính trị, đảng phái, giới tính, xu hướng tính dục, khuyết tật, bệnh tật, tiền sử bệnh, quê quán, gia cảnh'


class AtsConfig(models.Model):
    """Cấu hình tuyển dụng của công ty (một bản ghi / công ty)."""
    _name = 'sapiones.ats.config'
    _description = 'Cấu hình tuyển dụng'

    name = fields.Char(default='Cấu hình tuyển dụng')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company,
                                 ondelete='cascade')

    # ---------- lịch phỏng vấn ----------
    slot_minutes = fields.Integer(string='Độ dài một khung phỏng vấn (phút)', default=30)
    horizon_days = fields.Integer(string='Xếp lịch trong vòng (ngày tới)', default=14)
    reminder_hours = fields.Integer(string='Gửi email nhắc trước (giờ)', default=24)
    wait_alert_days = fields.Integer(string='Cảnh báo ứng viên chờ xếp lịch quá (ngày)', default=3)
    availability_alert_days = fields.Integer(string='Cảnh báo người phỏng vấn chưa khai lịch cho (ngày tới)',
                                             default=7)
    min_notice_hours = fields.Integer(string='Hẹn phỏng vấn sớm nhất sau (giờ)', default=2,
        help='Không đề xuất khung giờ sát hiện tại để ứng viên kịp nhận thư mời.')

    # ---------- AI ----------
    ai_enabled = fields.Boolean(string='Bật AI hỗ trợ phỏng vấn', default=False)
    ai_connected = fields.Boolean(string='Đã kết nối máy chủ AI Sapiones', compute='_compute_ai_connected')
    ai_question_count = fields.Integer(string='Số câu hỏi AI sinh', default=6)
    prohibited_topics = fields.Text(string='Chủ đề nhạy cảm', default=DEFAULT_PROHIBITED,
        help='Các chủ đề phân cách bằng dấu phẩy (xuống dòng cũng được). AI được dặn không hỏi các chủ đề này; '
             'câu hỏi nào chứa các cụm từ này sẽ bị loại khỏi danh sách gợi ý.')

    _company_uniq = models.Constraint('unique(company_id)', 'Mỗi công ty chỉ có một cấu hình tuyển dụng.')

    @api.model
    def _get(self, company=None):
        company = company or self.env.company
        cfg = self.sudo().search([('company_id', '=', company.id)], limit=1)
        return cfg or self.sudo().create({'company_id': company.id})

    def _compute_ai_connected(self):
        on = ai_available(self.env)
        for c in self:
            c.ai_connected = on

    def _ai_ready(self):
        """Bật AI và đã kết nối máy chủ Sapiones. Không gọi mạng."""
        self.ensure_one()
        return bool(self.ai_enabled and ai_available(self.env))

    def action_ai_quota(self):
        """Xem lượt miễn phí / credit còn lại (gọi máy chủ)."""
        try:
            q = quota(self.env)
        except AiError as e:
            return _ai_error_action(self.env, e)
        msg = _('Còn %(f)s/%(t)s ứng viên miễn phí · credit còn %(c)s đ · mỗi ứng viên %(p)s đ khi đã hết lượt miễn phí.',
                f=q.get('free_left', 0), t=q.get('free_total', 10), c='{:,.0f}'.format(q.get('credit_balance') or 0).replace(',', '.'),
                p='{:,.0f}'.format(q.get('price') or 0).replace(',', '.'))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'info', 'title': _('AI tuyển dụng'), 'message': msg, 'sticky': True}}

    def _prohibited(self):
        return [t.strip().lower() for t in re.split(r'[,;\n]', self.prohibited_topics or '') if t.strip()]

    @api.model
    def action_open(self):
        cfg = self._get()
        return {
            'type': 'ir.actions.act_window', 'name': _('Cài đặt tuyển dụng'), 'res_model': self._name,
            'res_id': cfg.id, 'view_mode': 'form', 'target': 'current',
        }


def _ai_error_action(env, e):
    """Đổi lỗi AI của máy chủ thành thông báo có nút cho người dùng (giao diện proxy AI, mục C)."""
    if e.code in NEED_CREDIT and e.buy_url:
        raise RedirectWarning(
            _('Đã dùng hết 10 ứng viên miễn phí. Mua credit để tiếp tục dùng AI phỏng vấn.') if e.code == 'need_credit'
            else _('Credit AI không đủ cho một ứng viên. Nạp thêm để tiếp tục.'),
            {'type': 'ir.actions.act_url', 'url': e.buy_url, 'target': 'new'},
            _('Mua credit') if e.code == 'need_credit' else _('Nạp thêm credit'))
    if e.code in NEED_CONNECT:
        msg = _('Chưa kết nối máy chủ AI của Sapiones (hoặc kết nối đã hết hiệu lực). Quản trị bấm '
                '"Kết nối Sapiones (miễn phí)" ở Cài đặt › Gói dịch vụ Sapiones rồi thử lại.')
        Lic = env['sapiones.license']
        if env.user.has_group('base.group_system') and hasattr(Lic, 'action_open_connect'):
            raise RedirectWarning(msg, Lic.action_open_connect(), _('Kết nối Sapiones (miễn phí)'))
        raise UserError(msg)
    if e.code in ('rate_limited', 'ai_unavailable'):
        raise UserError(_('AI đang bận, vui lòng thử lại sau ít phút.'))
    raise UserError(_('Không gọi được AI: %s') % e)
