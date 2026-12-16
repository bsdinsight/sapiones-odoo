"""Kết nối Sapiones (miễn phí) cho bản cài từ Odoo Apps / bản cài không mã.

Giao diện ở wizard/connect_wizard.py. Lời gọi máy chủ (_connect_start/_connect_verify/_connect_disconnect) do
license.py viết (Billing). Ở đây chỉ có các điểm nối chung:
- _connect_token(): token dùng chung cho AI và đăng tin sàn (ICP sapiones_license.connect_token).
- _after_connect(): hook rỗng; module khác (jobboard_connector) _inherit để làm việc của mình sau khi kết nối.
- action_open_connect(): mở wizard (nút "Đăng tin" khi chưa kết nối gọi hàm này).
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

TOKEN_PARAM = 'sapiones_license.connect_token'


class SapionesLicenseConnect(models.Model):
    _inherit = 'sapiones.license'

    connect_state = fields.Selection([('none', 'Chưa kết nối'), ('connected', 'Đã kết nối')],
                                     string='Kết nối Sapiones', compute='_compute_connect_state')

    def _compute_connect_state(self):
        st = 'connected' if self._connect_token() else 'none'
        for lic in self:
            lic.connect_state = st

    @api.model
    def _connect_token(self):
        return self.env['ir.config_parameter'].sudo().get_param(TOKEN_PARAM) or ''

    @api.model
    def _after_connect(self):
        """Gọi ngay sau khi kết nối thành công. Mặc định không làm gì."""
        return True

    @api.model
    def action_open_connect(self):
        if not self.env.user.has_group('base.group_system'):
            raise UserError(_('Cần người quản trị hệ thống bấm "Kết nối Sapiones (miễn phí)" ở '
                              'Cài đặt › Gói dịch vụ Sapiones.'))
        action = self.env['ir.actions.act_window']._for_xml_id('sapiones_license.action_connect_wizard')
        action['context'] = {}
        return action

    def action_disconnect(self):
        if not hasattr(self, '_connect_disconnect'):
            self.env['ir.config_parameter'].sudo().set_param(TOKEN_PARAM, False)
        else:
            self._connect_disconnect()
        return True
