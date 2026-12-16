from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'sapiones_license')
class TestKyThanhToan(TransactionCase):
    """Khách chọn kỳ 6 tháng (trả 6) hoặc 1 năm (trả 10) — anh Đại chốt 16/12/2026."""

    def test_mac_dinh_6_thang(self):
        L = self.env['sapiones.license'].sudo()
        self.assertEqual(L._get().billing_term, '6')
        self.assertEqual(L._billing_payload()['term_months'], 6)

    def test_chon_1_nam_gui_len_may_chu(self):
        L = self.env['sapiones.license'].sudo()
        L._get().billing_term = '12'
        self.assertEqual(L._billing_payload()['term_months'], 12)
