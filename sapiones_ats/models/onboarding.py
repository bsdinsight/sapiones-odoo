# -*- coding: utf-8 -*-
"""Thông tin nhận việc ứng viên tự nhập (BRD FR6.3–6.6).

* Danh mục trường cấu hình được (FR6.4 "theo yêu cầu của hệ thống HR đích, vd Workday") — mã trường = khoá khi đồng bộ.
* Trường nhạy cảm (CCCD, tài khoản ngân hàng...) MÃ HOÁ khi lưu (Fernet/AES) và CHE một phần khi hiển thị (FR6.6).

Khoá mã hoá: ưu tiên `sapiones_ats_key` trong odoo.conf (hoặc biến môi trường SAPIONES_ATS_KEY) — đặt ở máy chủ,
KHÔNG nằm trong CSDL. Không cấu hình → suy ra từ database.secret (vẫn mã hoá, nhưng khoá nằm cùng CSDL: chỉ dùng
cho môi trường thử).
"""
import base64
import hashlib
import os
import re

from cryptography.fernet import Fernet, InvalidToken

from odoo import api, fields, models, tools, _
from odoo.exceptions import AccessError, ValidationError

ENC_PREFIX = 'enc:'


def _fernet(env):
    key = tools.config.get('sapiones_ats_key') or os.environ.get('SAPIONES_ATS_KEY')
    if not key:
        key = env['ir.config_parameter'].sudo().get_param('database.secret') or 'sapiones'
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(('sapiones-ats:' + key).encode()).digest()))


def encrypt(env, value):
    if not value:
        return value
    return ENC_PREFIX + _fernet(env).encrypt(value.encode()).decode()


def decrypt(env, value):
    if not value or not value.startswith(ENC_PREFIX):
        return value
    try:
        return _fernet(env).decrypt(value[len(ENC_PREFIX):].encode()).decode()
    except InvalidToken:
        return _('[không giải mã được — sai khoá]')


def mask(value, keep=4):
    if not value:
        return value
    v = str(value)
    if len(v) <= keep:
        return '•' * len(v)
    return '•' * (len(v) - keep) + v[-keep:]


class OnboardField(models.Model):
    _name = 'sapiones.onboard.field'
    _description = 'Trường thông tin nhận việc'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Nhãn hiển thị', required=True, translate=True)
    code = fields.Char(string='Mã trường (khi đồng bộ)', required=True,
                       help='Khoá dùng khi đồng bộ sang hệ thống HR (vd. tên trường Workday) và cột trong tệp xuất.')
    input_type = fields.Selection([
        ('text', 'Chữ'), ('date', 'Ngày (dd/mm/yyyy)'), ('digits', 'Chỉ chữ số'),
        ('email', 'Email'), ('phone', 'Số điện thoại'),
    ], string='Kiểu nhập', default='text', required=True)
    regex = fields.Char(string='Định dạng (biểu thức chính quy)',
                        help='Tuỳ chọn. Vd. CCCD: ^\\d{12}$')
    min_len = fields.Integer(string='Độ dài tối thiểu')
    max_len = fields.Integer(string='Độ dài tối đa', default=200)
    hint = fields.Char(string='Gợi ý cho ứng viên')
    required = fields.Boolean(string='Bắt buộc', default=True)
    sensitive = fields.Boolean(string='Dữ liệu nhạy cảm (mã hoá + che)',
                               help='Mã hoá khi lưu, chỉ hiện 4 ký tự cuối; xem đầy đủ phải ghi nhật ký.')
    active = fields.Boolean(string='Đang dùng', default=True)

    _code_uniq = models.Constraint('unique(code)', 'Mã trường đã tồn tại.')

    def _validate(self, raw):
        """Trả về (giá trị chuẩn hoá, thông báo lỗi | None)."""
        self.ensure_one()
        v = (raw or '').strip()
        if not v:
            return v, (_('Vui lòng nhập %s.') % self.name) if self.required else None
        if self.input_type == 'digits':
            v = re.sub(r'[\s.\-]', '', v)
            if not v.isdigit():
                return v, _('%s chỉ gồm chữ số.') % self.name
        elif self.input_type == 'date':
            m = re.match(r'^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$', v)
            if not m:
                return v, _('%s theo dạng ngày/tháng/năm, vd 05/09/1999.') % self.name
            d, mo, y = (int(x) for x in m.groups())
            try:
                v = fields.Date.to_date('%04d-%02d-%02d' % (y, mo, d)).strftime('%d/%m/%Y')
            except ValueError:
                return v, _('%s không phải ngày hợp lệ.') % self.name
        elif self.input_type == 'email':
            if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', v):
                return v, _('%s chưa đúng định dạng email.') % self.name
        elif self.input_type == 'phone':
            digits = re.sub(r'\D', '', v)
            if len(digits) < 9:
                return v, _('%s chưa đúng.') % self.name
        if self.min_len and len(v) < self.min_len:
            return v, _('%(n)s cần ít nhất %(k)s ký tự.', n=self.name, k=self.min_len)
        if self.max_len and len(v) > self.max_len:
            return v, _('%(n)s tối đa %(k)s ký tự.', n=self.name, k=self.max_len)
        if self.regex:
            try:
                if not re.match(self.regex, v):
                    return v, _('%s chưa đúng định dạng.') % self.name
            except re.error:
                pass
        return v, None


class OnboardValue(models.Model):
    _name = 'sapiones.onboard.value'
    _description = 'Thông tin nhận việc của ứng viên'
    _order = 'sequence, id'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade', index=True)
    field_id = fields.Many2one('sapiones.onboard.field', string='Trường', required=True, ondelete='restrict')
    sequence = fields.Integer(related='field_id.sequence', store=True)
    code = fields.Char(related='field_id.code', string='Mã')
    sensitive = fields.Boolean(related='field_id.sensitive', string='Nhạy cảm')
    value_store = fields.Char(string='Giá trị lưu (đã mã hoá nếu nhạy cảm)', groups='base.group_system')
    value_display = fields.Char(string='Giá trị', compute='_compute_value_display')

    _uniq = models.Constraint('unique(candidate_id, field_id)', 'Trùng trường thông tin nhận việc.')

    @api.depends('value_store', 'field_id.sensitive')
    def _compute_value_display(self):
        for v in self:
            plain = decrypt(self.env, v.sudo().value_store)
            v.value_display = mask(plain) if v.field_id.sensitive else plain

    def _plain(self):
        self.ensure_one()
        return decrypt(self.env, self.sudo().value_store)

    @api.model
    def _set(self, candidate, field, value):
        stored = encrypt(self.env, value) if field.sensitive and value else value
        rec = self.sudo().search([('candidate_id', '=', candidate.id), ('field_id', '=', field.id)], limit=1)
        if rec:
            rec.value_store = stored
        else:
            rec = self.sudo().create({'candidate_id': candidate.id, 'field_id': field.id, 'value_store': stored})
        return rec

    def action_reveal(self):
        """Xem đầy đủ trường nhạy cảm — chỉ HR, ghi nhật ký kiểm tra."""
        self.ensure_one()
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_('Chỉ HR được xem đầy đủ dữ liệu nhạy cảm.'))
        self.env['sapiones.ats.audit']._log('sensitive_view', self.candidate_id, note=_('Xem đầy đủ: %s') % self.field_id.name)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': self.field_id.name, 'message': self._plain() or '', 'sticky': True, 'type': 'warning'},
        }
