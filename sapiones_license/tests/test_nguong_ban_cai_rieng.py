from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

LIC = 'odoo.addons.sapiones_license.models.license._verify_token'


@tagged('post_install', '-at_install', 'sapiones_license')
class TestNguongBanCaiRieng(TransactionCase):
    """Bản cài riêng không mã: 1 quản trị + 10 nhân viên tính phí (anh Đại 14/12, BA 15/12/2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.ICP.set_param('sapiones_license.mode', '')
        cls.ICP.set_param('sapiones_license.onprem_grace_until', '')
        cls.L = cls.env['sapiones.license'].sudo()
        cls.lic = cls.L._get()
        cls.lic.license_key = False
        # Không phụ thuộc dữ liệu sẵn có của DB thử: ngưỡng = số đang tính + 10.
        cls.ICP.set_param('sapiones_license.free_admin', str(max(1, cls.L._count_admin())))
        cls.ICP.set_param('sapiones_license.free_mobile', str(cls.L._count_mobile() + 10))
        cls.seen = fields.Datetime.now()

    def _emps(self, n):
        return self.env['hr.employee'].sudo().create(
            [{'name': 'NV %d' % i, 'sapiones_mobile_last_seen': self.seen} for i in range(n)])

    def test_10_khong_chan_11_chan(self):
        self._emps(10)
        self.assertTrue(self.L.check_app('hr'))
        self._emps(1)
        with self.assertRaises(UserError):
            self.L.check_app('hr')

    def test_nhan_vien_khong_dung_khong_tinh(self):
        self.env['hr.employee'].sudo().create([{'name': 'Chỉ có hồ sơ %d' % i} for i in range(15)])
        self.assertTrue(self.L.check_app('hr'), 'hồ sơ không lương, không dùng thì không tính')

    def test_an_han(self):
        self._emps(11)
        self.ICP.set_param('sapiones_license.onprem_grace_until',
                           fields.Date.to_string(fields.Date.today() + timedelta(days=5)))
        self.assertTrue(self.L.check_app('hr'))
        self.ICP.set_param('sapiones_license.onprem_grace_until',
                           fields.Date.to_string(fields.Date.today() - timedelta(days=1)))
        with self.assertRaises(UserError):
            self.L.check_app('hr')

    def test_co_ma_khong_chan(self):
        self._emps(11)
        with patch(LIC, return_value={'cust': 'Khách thử', 'seats': 500, 'apps': '*'}):
            self.lic.license_key = 'SAP1.x.y'
            self.lic.invalidate_recordset()
            self.assertEqual(self.lic.state, 'licensed')
            self.assertTrue(self.L.check_app('hr'))


@tagged('post_install', '-at_install', 'sapiones_license')
class TestCoHris(TransactionCase):
    """Cờ 'hris' riêng trong mã ký, không nằm trong apps='*'; SaaS mở khi đang trong kỳ trả phí."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.L = cls.env['sapiones.license'].sudo()
        cls.lic = cls.L._get()

    def _key(self, payload):
        self.ICP.set_param('sapiones_license.mode', '')
        with patch(LIC, return_value=payload):
            self.lic.license_key = 'SAP1.%s.h' % len(str(payload))
            self.lic.invalidate_recordset()
            self.lic._compute_license()

    def test_ma_sao_khong_mo_hris(self):
        self._key({'cust': 'K', 'seats': 100, 'apps': '*'})
        with self.assertRaises(UserError):
            self.L.check_app('hris')

    def test_ma_co_hris(self):
        self._key({'cust': 'K', 'seats': 100, 'apps': '*', 'hris': True})
        self.assertTrue(self.L.check_app('hris'))

    def test_saas_theo_ky_tra_phi(self):
        self.ICP.set_param('sapiones_license.mode', 'saas')
        self.lic.write({'paid_admin': 0, 'paid_mobile': 0, 'period_end': False})
        with self.assertRaises(UserError):
            self.L.check_app('hris')
        self.lic.write({'paid_mobile': 5, 'period_end': fields.Date.today() + timedelta(days=30)})
        self.assertTrue(self.L.check_app('hris'))
