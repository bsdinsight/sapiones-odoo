"""Chi phí công tác thành gói mua thêm (anh Đại chốt 16/12/2026).

Bản cài riêng: mã cũ (không có cờ 'spend') / không mã được dùng tiếp 30 ngày từ lúc nâng cấp,
lưu ở sapiones_license.spend_grace_until. SaaS: theo spend_enabled do máy chủ BSD trả về.
"""
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Lic = env['sapiones.license']
    if Lic._is_saas():
        return
    env['ir.config_parameter'].sudo().set_param(
        'sapiones_license.spend_grace_until',
        fields.Date.to_string(fields.Date.context_today(Lic) + timedelta(days=30)))
