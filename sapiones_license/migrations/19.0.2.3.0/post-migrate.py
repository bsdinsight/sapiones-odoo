"""Ngưỡng miễn phí bản cài riêng: 20 nhân viên → 1 quản trị + 10 nhân viên tính phí (anh Đại chốt 14/12/2026).

- Bỏ tham số cũ sapiones_license.free_seats. Giá trị khác 20 (BSD từng đặt riêng) chỉ ghi log để
  BSD xem lại, không tự quy đổi.
- Bản cài riêng KHÔNG mã đang vượt ngưỡng mới: ân hạn 30 ngày kể từ lúc nâng cấp (BA chốt 15/12/2026),
  lưu ở sapiones_license.onprem_grace_until. Có mã hợp lệ / SaaS: không đổi gì.
- Gói Dự án: bản cài riêng (mọi mã cũ, không mã) ân hạn 30 ngày ở sapiones_license.project_grace_until.
"""
import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ICP = env['ir.config_parameter'].sudo()
    old = ICP.get_param('sapiones_license.free_seats')
    if old:
        if old.strip() != '20':
            _logger.warning('Sapiones: bỏ tham số free_seats=%s (khác 20) — BSD xem lại hạn mức của khách này.', old)
        ICP.search([('key', '=', 'sapiones_license.free_seats')]).unlink()
    Lic = env['sapiones.license']
    if Lic._is_saas():
        return
    # Gói Dự án thành mua thêm: mã cũ (không có cờ 'project') / không mã được dùng tiếp 30 ngày.
    ICP.set_param('sapiones_license.project_grace_until',
                  fields.Date.to_string(fields.Date.context_today(Lic) + timedelta(days=30)))
    lic = Lic._get()
    if lic.state in ('licensed', 'eval'):
        return
    admin, count = Lic._count_admin(), env['hr.employee'].sudo().search_count([('active', '=', True)])
    if admin > Lic._saas_num('free_admin') or count > Lic._free_seats():
        until = fields.Date.context_today(Lic) + timedelta(days=30)
        ICP.set_param('sapiones_license.onprem_grace_until', fields.Date.to_string(until))
        _logger.info('Sapiones: bản cài riêng không mã có %s quản trị / %s nhân viên — ân hạn tới %s.',
                     admin, count, until)
