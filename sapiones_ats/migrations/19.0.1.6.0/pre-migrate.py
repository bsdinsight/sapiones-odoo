# -*- coding: utf-8 -*-
"""Trước khi nạp 19.0.1.6.0: gỡ các view Workday cũ (tệp workday_views.xml đã bỏ) vì chúng tham chiếu trường đã chuyển
sang "Kết nối hệ thống HR" — để nguyên thì kiểm tra view sẽ lỗi trước khi Odoo kịp tự dọn."""


def migrate(cr, version):
    cr.execute("""
        DELETE FROM ir_ui_view WHERE id IN (
            SELECT res_id FROM ir_model_data
             WHERE module = 'sapiones_ats' AND model = 'ir.ui.view'
               AND name IN ('view_ats_config_form_workday', 'view_store_form_workday', 'view_requisition_form_workday',
                            'view_ats_config_form_c'))
    """)
    cr.execute("""
        DELETE FROM ir_model_data WHERE module = 'sapiones_ats' AND model = 'ir.ui.view'
           AND name IN ('view_ats_config_form_workday', 'view_store_form_workday', 'view_requisition_form_workday',
                            'view_ats_config_form_c')
    """)
