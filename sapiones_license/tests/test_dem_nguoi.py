from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'sapiones_license')
class TestDemNguoi(TransactionCase):
    """Đếm người quản trị theo nhóm quyền; người dùng = app ∪ web ∪ cổng, mỗi người một lần/tháng
    (đặc tả dac_ta_dem_nguoi_quan_tri.md, BA duyệt 14/12/2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.L = cls.env['sapiones.license'].sudo()
        cls.Users = cls.env['res.users'].sudo().with_context(no_reset_password=True)
        cls.Emp = cls.env['hr.employee'].sudo()
        cls.month = fields.Date.context_today(cls.L).replace(day=1)
        cls.start = fields.Datetime.to_datetime(cls.month)
        cls.g_user = cls.env.ref('base.group_user')
        cls.g_portal = cls.env.ref('base.group_portal')
        cls.a0, cls.m0 = cls.L._count_admin(), cls.L._count_mobile()

    def _user(self, login, groups):
        return self.Users.create({'name': login, 'login': login, 'group_ids': [(6, 0, [g.id for g in groups])]})

    def _seen(self, user):
        self.env.cr.execute('UPDATE res_users SET sapiones_last_seen = %s WHERE id = %s',
                            (self.start + timedelta(hours=2), user.id))
        user.invalidate_recordset(['sapiones_last_seen'])

    def test_quan_tri_theo_nhom(self):
        self._user('t_hr', [self.g_user, self.env.ref('hr.group_hr_user')])
        self._user('t_kt', [self.g_user, self.env.ref('hr.group_hr_manager')])
        head = self._user('t_truong', [self.g_user])
        self.assertEqual(self.L._count_admin(), self.a0 + 2, 'trưởng bộ phận không tính quản trị')
        self.assertEqual(self.L._count_mobile(), self.m0, 'chưa mở trong tháng thì chưa tính')
        self._seen(head)
        self.assertEqual(self.L._count_mobile(), self.m0 + 1)

    def test_mot_nguoi_mot_lan(self):
        u = self._user('t_ca_hai', [self.g_user])
        e = self.Emp.create({'name': 'Vừa web vừa app', 'user_id': u.id})
        self._seen(u)
        e.sapiones_mobile_last_seen = self.start + timedelta(hours=1)
        self.assertEqual(self.L._count_mobile(), self.m0 + 1)

    def test_quan_tri_khong_dem_lai(self):
        u = self._user('t_hr2', [self.g_user, self.env.ref('hr.group_hr_user')])
        e = self.Emp.create({'name': 'HR dùng app', 'user_id': u.id})
        e.sapiones_mobile_last_seen = self.start + timedelta(hours=1)
        self._seen(u)
        self.assertEqual(self.L._count_mobile(), self.m0)

    def test_cong_chi_nhan_vien_dang_lam(self):
        p = self._user('t_cong', [self.g_portal])
        self.Emp.create({'name': 'Nhân viên dùng /my', 'user_id': p.id})
        cand = self._user('t_ung_vien', [self.g_portal])
        p._sapiones_touch_web()
        cand._sapiones_touch_web()
        self.assertTrue(p.sapiones_last_seen)
        self.assertFalse(cand.sapiones_last_seen, 'ứng viên / khách không ghi')

    def test_nguoi_da_nghi_khong_ghi(self):
        gone = self.Emp.create({'name': 'Đã nghỉ', 'active': False})
        gone._sapiones_touch_mobile()
        self.assertFalse(gone.sapiones_mobile_last_seen)
        dang_lam = self.Emp.create({'name': 'Đang làm'})
        dang_lam._sapiones_touch_mobile()
        self.assertTrue(dang_lam.sapiones_mobile_last_seen)
        if 'departure_date' in self.Emp._fields:
            nghi = self.Emp.create({'name': 'Có ngày nghỉ'})
            nghi.departure_date = fields.Date.context_today(nghi) - timedelta(days=1)
            nghi._sapiones_touch_mobile()
            self.assertFalse(nghi.sapiones_mobile_last_seen)

    def test_ha_quyen_giu_cao_diem(self):
        self.env['ir.config_parameter'].sudo().set_param('sapiones_license.mode', 'saas')
        self.env['ir.config_parameter'].sudo().set_param('sapiones_license.tenant_token', 'thu')
        u = self._user('t_ha_quyen', [self.g_user, self.env.ref('hr.group_hr_manager')])
        self.L._track_usage()
        row = self.env['sapiones.license.usage'].sudo().search([('month', '=', self.month)], limit=1)
        peak = row.admin_peak
        u.write({'group_ids': [(6, 0, [self.g_user.id])]})
        self.assertEqual(self.L._count_admin(), peak - 1)
        self.assertEqual(row.admin_peak, peak)
