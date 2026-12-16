from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'sapiones_license')
class TestBillableMobile(TransactionCase):
    """Hook _billable_mobile_domain: số "nhân viên dùng app" giữ nguyên như trước khi tách hook."""

    def test_count_unchanged_by_hook(self):
        License = self.env['sapiones.license']
        Emp = self.env['hr.employee'].sudo().with_context(active_test=False)
        month = fields.Date.context_today(License).replace(day=1)
        start = fields.Datetime.to_datetime(month)
        before = Emp.search_count([('sapiones_mobile_last_seen', '>=', start)])
        a = Emp.create({'name': 'Dùng app tháng này'})
        b = Emp.create({'name': 'Dùng app tháng trước'})
        c = Emp.create({'name': 'Đã lưu trữ, dùng app tháng này', 'active': False})
        a.sapiones_mobile_last_seen = start + timedelta(hours=1)
        b.sapiones_mobile_last_seen = start - timedelta(days=3)
        c.sapiones_mobile_last_seen = start + timedelta(hours=2)
        legacy = Emp.search_count([('sapiones_mobile_last_seen', '>=', start)])
        self.assertEqual(legacy, before + 2)
        if 'sapiones_alumni_since' not in Emp._fields:
            # Không cài phân hệ thu hẹp miền: đếm đúng như công thức cũ.
            self.assertEqual(License._count_mobile(month), legacy)
            self.assertEqual(License._billable_mobile_domain(month),
                             [('sapiones_mobile_last_seen', '>=', start)])
        else:
            self.assertLessEqual(License._count_mobile(month), legacy)
