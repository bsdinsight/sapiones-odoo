"""Wizard "Kết nối Sapiones (miễn phí)": nhập email công ty → nhận mã OTP qua email → nhập mã → lưu connect_token.

Một token dùng chung cho AI tuyển dụng và đăng tin lên sàn tuyendung.sapiones.com.
"""
import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

ERRORS = {
    'email_invalid': 'Email không hợp lệ.',
    'company_required': 'Vui lòng nhập tên công ty.',
    'mst_invalid': 'Mã số thuế không hợp lệ (10 hoặc 13 chữ số).',
    'rate_limited': 'Gửi mã quá nhiều lần. Vui lòng thử lại sau ít phút.',
    'mail_failed': 'Không gửi được email mã xác nhận. Kiểm tra lại địa chỉ email hoặc thử lại sau.',
    'otp_wrong': 'Mã xác nhận không đúng.',
    'otp_expired': 'Mã xác nhận đã hết hạn. Bấm "Gửi lại mã".',
    'too_many': 'Nhập sai quá nhiều lần. Bấm "Gửi lại mã" để nhận mã mới.',
    'request_invalid': 'Phiên xác nhận không còn hiệu lực. Bấm "Gửi lại mã".',
    'not_connected': 'Không kết nối được máy chủ Sapiones. Kiểm tra mạng của máy chủ Odoo rồi thử lại.',
    'ai_unavailable': 'Máy chủ Sapiones đang bận. Vui lòng thử lại sau ít phút.',
}


class SapionesLicenseConnectWizard(models.TransientModel):
    _name = 'sapiones.license.connect.wizard'
    _description = 'Kết nối Sapiones (miễn phí)'

    step = fields.Selection([('form', 'Thông tin'), ('code', 'Mã xác nhận'), ('done', 'Xong')],
                            default='form', required=True)
    email = fields.Char(string='Email công ty', default=lambda s: s.env.user.email)
    company = fields.Char(string='Tên công ty', default=lambda s: s.env.company.name)
    mst = fields.Char(string='Mã số thuế', default=lambda s: s.env.company.vat)
    name = fields.Char(string='Người liên hệ', default=lambda s: s.env.user.name)
    request_id = fields.Char()
    code = fields.Char(string='Mã xác nhận')
    message = fields.Text(readonly=True)
    error = fields.Text(readonly=True)

    def _friendly(self, e):
        _t = self.env._
        code = getattr(e, 'code', None)
        if code == 'company_exists':
            hint = getattr(e, 'owner_hint', '') or _t('một email khác')
            return _t('Công ty này đã được kết nối bởi %s. Dùng email đó để kết nối, hoặc liên hệ BSD nếu '
                      'người đó đã nghỉ.', hint)
        msg = ERRORS.get(code)
        return _t(msg) if msg else (e.args[0] if e.args else str(e))

    def _lic(self):
        Lic = self.env['sapiones.license'].sudo()
        if not hasattr(Lic, '_connect_start'):
            raise UserError(_('Bản cài này chưa có chức năng kết nối. Cập nhật module Sapiones lên bản mới nhất.'))
        return Lic

    def _check_admin(self):
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_('Chỉ người quản trị hệ thống được kết nối Sapiones.'))

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Kết nối Sapiones (miễn phí)')}

    def action_send(self):
        self.ensure_one()
        self._check_admin()
        Lic = self._lic()
        email = (self.email or '').strip()
        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            raise UserError(_(ERRORS['email_invalid']))
        if not (self.company or '').strip():
            raise UserError(_(ERRORS['company_required']))
        mst = re.sub(r'\D', '', self.mst or '')
        try:
            res = Lic._connect_start(email, self.company.strip(), mst=mst, name=(self.name or '').strip())
        except UserError as e:
            raise UserError(self._friendly(e)) from e
        minutes = max(1, int((res or {}).get('expires_in') or 600) // 60)
        self.write({'step': 'code', 'request_id': (res or {}).get('request_id'), 'code': False, 'error': False,
                    'message': _('Đã gửi mã xác nhận tới %(email)s. Mã có hiệu lực %(m)s phút.', email=email, m=minutes)})
        return self._reopen()

    def action_resend(self):
        self.write({'step': 'form'})
        return self.action_send()

    def action_back(self):
        self.write({'step': 'form', 'code': False, 'error': False, 'message': False})
        return self._reopen()

    def action_verify(self):
        self.ensure_one()
        self._check_admin()
        Lic = self._lic()
        code = re.sub(r'\s', '', self.code or '')
        if not code:
            raise UserError(_('Nhập mã xác nhận trong email.'))
        try:
            res = Lic._connect_verify(self.request_id, code) or {}
        except UserError as e:
            raise UserError(self._friendly(e)) from e
        warn = ''
        try:
            with self.env.cr.savepoint():
                Lic._after_connect()
        except Exception as e:  # việc của module khác (sàn) không được làm hỏng kết nối
            _logger.warning('sapiones_license: _after_connect lỗi: %s', e)
            warn = _('\n\nChưa nối được sàn tuyển dụng (%s). Có thể thử lại ở Tuyển dụng › Cấu hình.') % e
        self.write({'step': 'done', 'error': False, 'message': _(
            'Đã kết nối %(co)s với Sapiones. AI tuyển dụng (10 ứng viên miễn phí) và đăng tin lên '
            'tuyendung.sapiones.com đã sẵn sàng.', co=res.get('company') or self.company) + warn})
        return self._reopen()
