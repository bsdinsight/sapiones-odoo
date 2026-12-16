# -*- coding: utf-8 -*-
"""Công tắc "Tuyển theo nhiều cửa hàng/chi nhánh": DB đã có Vùng hoặc Cửa hàng thì tự BẬT để màn hình không đổi.
DB chưa có (khách mới, khuôn workspace) thì để TẮT."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Store = env['sapiones.store'].with_context(active_test=False)
    Region = env['sapiones.store.region'].with_context(active_test=False)
    n_store, n_region = Store.search_count([]), Region.search_count([])
    on = bool(n_store or n_region)
    env['sapiones.ats.config']._set_multi_store(on)
    _logger.info('sapiones_ats: công tắc nhiều cửa hàng = %s (%s cửa hàng, %s vùng)', on, n_store, n_region)
