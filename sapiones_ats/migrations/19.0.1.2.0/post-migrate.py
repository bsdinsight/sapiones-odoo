# -*- coding: utf-8 -*-
"""Nâng cấp lên 19.0.1.2.0 (đợt C): bổ sung "ngày đậu" cho ứng viên đã đậu phỏng vấn trước khi có trường này,
để báo cáo chỉ tiêu tháng đếm đúng."""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    from odoo.addons.sapiones_ats.hooks import backfill_passed_date
    backfill_passed_date(env)
