# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMultiStoreSwitch(TransactionCase):
    """Công tắc "Tuyển theo nhiều cửa hàng/chi nhánh": tắt thì người dùng HR không thấy Vùng/Cửa hàng."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_user = cls.env['res.users'].create({
            'name': 'HR thử công tắc', 'login': 'hr_multi_store_test',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id, cls.env.ref('hr.group_hr_user').id])],
        })
        cls.hr_manager = cls.env['res.users'].create({
            'name': 'QL thử công tắc', 'login': 'hrm_multi_store_test',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id, cls.env.ref('hr.group_hr_manager').id])],
        })
        cls.Config = cls.env['sapiones.ats.config']
        cls.store_menus = [cls.env.ref(x) for x in (
            'sapiones_ats.menu_cfg_store', 'sapiones_ats.menu_region', 'sapiones_ats.menu_store',
            'sapiones_ats.menu_target', 'sapiones_ats.menu_report_headcount')]

    def _visible(self, user):
        """Menu người dùng thực sự thấy: bản thân và mọi menu cha đều được phép (giao diện dựng cây từ gốc)."""
        self.env.registry.clear_cache()
        ids = set(self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())
        menus = self.env['ir.ui.menu'].sudo().browse(ids)
        return {m.id for m in menus if all(p.id in ids for p in self._ancestors(m))}

    @staticmethod
    def _ancestors(menu):
        out, p = [], menu.parent_id
        while p:
            out.append(p)
            p = p.parent_id
        return out

    def _set(self, on):
        cfg = self.Config._get()
        cfg.multi_store = on
        self.assertEqual(self.Config._multi_store_on(), on)

    def test_off_hides_store_menus(self):
        self._set(False)
        for user in (self.hr_user, self.hr_manager):
            vis = self._visible(user)
            for m in self.store_menus:
                self.assertNotIn(m.id, vis, '%s vẫn thấy menu %s khi công tắc tắt' % (user.login, m.complete_name))
            self.assertFalse(user.has_group('sapiones_ats.group_multi_store'))
        # luồng chính vẫn còn
        vis = self._visible(self.hr_user)
        for x in ('sapiones_recruitment_vn.menu_requisition', 'sapiones_ats.menu_requisition_posted',
                  'sapiones_ats.menu_candidate_list', 'sapiones_ats.menu_interview', 'sapiones_ats.menu_report_candidate'):
            self.assertIn(self.env.ref(x).id, vis, x)

    def test_on_shows_store_menus(self):
        self._set(True)
        vis = self._visible(self.hr_manager)
        for m in self.store_menus:
            self.assertIn(m.id, vis, 'quản lý HR không thấy %s khi công tắc bật' % m.complete_name)
        self.assertTrue(self.hr_user.has_group('sapiones_ats.group_multi_store'))
        # HR thường thấy báo cáo chỉ tiêu nhưng không thấy cấu hình Vùng/Cửa hàng (chỉ quản lý)
        vis = self._visible(self.hr_user)
        self.assertIn(self.env.ref('sapiones_ats.menu_target').id, vis)
        self.assertNotIn(self.env.ref('sapiones_ats.menu_store').id, vis)

    def test_off_hides_store_on_forms_and_apply(self):
        self._set(False)
        arch = self.env['sapiones.candidate'].with_user(self.hr_user).get_views([(False, 'form')])['views']['form']['arch']
        self.assertNotIn('name="store_id"', arch)
        req = self.env['sapiones.recruitment.requisition'].create({'job_title': 'Thử công tắc'})
        region = self.env['sapiones.store.region'].create({'name': 'Vùng thử', 'code': 'VT'})
        self.env['sapiones.store'].create({'name': 'CH thử', 'code': 'CHT', 'region_id': region.id})
        self.assertFalse(req._apply_stores(), 'form ứng tuyển vẫn cho chọn cửa hàng khi công tắc tắt')
        self._set(True)
        self.assertTrue(req._apply_stores())
