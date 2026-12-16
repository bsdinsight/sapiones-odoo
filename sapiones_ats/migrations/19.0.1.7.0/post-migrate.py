# -*- coding: utf-8 -*-
"""Sau 19.0.1.7.0: trường nhận việc mẫu "Địa chỉ thường trú" (noupdate) chuyển sang kiểu Địa chỉ VN nếu còn là chữ."""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    f = env.ref('sapiones_ats.of_address', raise_if_not_found=False)
    if f and f.input_type == 'text':
        f.input_type = 'vn_address'
