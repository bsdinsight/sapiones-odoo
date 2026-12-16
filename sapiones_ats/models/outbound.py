# -*- coding: utf-8 -*-
"""Công tắc gửi dữ liệu ra ngoài (yêu cầu của Odoo Apps: khách phải chủ động bật trước khi app gọi dịch vụ ngoài).

Mỗi tính năng một tham số hệ thống `sapiones_ats.allow_<key>`: '1' bật, '0' tắt. Chưa đặt thì theo nơi chạy:
SaaS (sapiones_license.mode = saas) mặc định BẬT vì đã nằm trong hợp đồng dịch vụ; bản cài riêng / tải từ
Odoo Apps mặc định TẮT.
"""
from odoo import fields, models, _
from odoo.exceptions import UserError

OUTBOUND = {
    'facebook': 'Đăng tin lên fanpage Facebook (graph.facebook.com)',
    'jobboard': 'Đồng bộ với sàn tuyendung.sapiones.com',
    'turnstile': 'Chống bot ở trang ứng tuyển (Cloudflare Turnstile)',
}


def outbound_allowed(env, key):
    icp = env['ir.config_parameter'].sudo()
    val = icp.get_param('sapiones_ats.allow_%s' % key)
    if val in ('1', '0'):
        return val == '1'
    return icp.get_param('sapiones_license.mode') == 'saas'


def check_outbound(env, key):
    if not outbound_allowed(env, key):
        raise UserError(_('"%(f)s" đang tắt nên chưa gửi gì ra ngoài. Quản trị bật ở Tuyển dụng › Cấu hình › '
                          'Cấu hình tuyển dụng › Gửi dữ liệu ra ngoài.', f=OUTBOUND[key]))


class AtsConfig(models.Model):
    _inherit = 'sapiones.ats.config'

    allow_facebook = fields.Boolean(string='Đăng tin lên Facebook', compute='_compute_allow', inverse='_inverse_allow',
        help='Bật thì nội dung tin tuyển dụng được gửi tới Facebook (Meta) để đăng lên fanpage đã gắn.')
    allow_jobboard = fields.Boolean(string='Đồng bộ sàn tuyendung.sapiones.com', compute='_compute_allow',
        inverse='_inverse_allow',
        help='Bật thì tin tuyển dụng, trạng thái hồ sơ và lịch phỏng vấn được đồng bộ với sàn tuyển dụng Sapiones; '
             'hồ sơ ứng tuyển trên sàn được kéo về. Không gửi điểm hay ghi chú nội bộ.')
    allow_turnstile = fields.Boolean(string='Chống bot Cloudflare Turnstile', compute='_compute_allow',
        inverse='_inverse_allow',
        help='Bật thì trang ứng tuyển tải mã Turnstile của Cloudflare và gửi địa chỉ IP người nộp để kiểm tra bot.')

    def _compute_allow(self):
        vals = {k: outbound_allowed(self.env, k) for k in OUTBOUND}
        for c in self:
            c.allow_facebook, c.allow_jobboard, c.allow_turnstile = vals['facebook'], vals['jobboard'], vals['turnstile']

    def _inverse_allow(self):
        icp = self.env['ir.config_parameter'].sudo()
        for c in self[:1]:
            for k in OUTBOUND:
                icp.set_param('sapiones_ats.allow_%s' % k, '1' if c['allow_%s' % k] else '0')
