# -*- coding: utf-8 -*-
"""Nâng cấp lên 19.0.1.6.0: kết nối HR theo danh mục + nhiều fanpage.

* Cấu hình cũ (một kết nối gắn cứng trên Cấu hình tuyển dụng: hris_provider, hris_url..., wd_*) → 1 bản ghi
  "Kết nối hệ thống HR" và chọn làm kết nối mặc định của công ty.
* Mã Workday cũ trên cửa hàng (wd_org_id, wd_location_id) và yêu cầu tuyển dụng (wd_job_profile_id, wd_position_id)
  → bảng Ánh xạ mã.
* Facebook Page cũ trên Cấu hình (facebook_page_id + token) → 1 "Fanpage tuyển dụng" dùng chung.
Các cột cũ vẫn để nguyên trong CSDL (Odoo không tự xoá) — không mất dữ liệu nếu cần đối chiếu.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

WD_FIELDS = ['wd_host', 'wd_tenant', 'wd_version', 'wd_auth', 'wd_username', 'wd_password', 'wd_token_url',
             'wd_client_id', 'wd_client_secret', 'wd_refresh_token', 'wd_auto_complete', 'wd_run_now', 'wd_hire_reason',
             'wd_hire_reason_type', 'wd_employee_type', 'wd_employee_type_type', 'wd_time_full', 'wd_time_part',
             'wd_time_type_type', 'wd_org_id_type', 'wd_location_id_type', 'wd_job_profile_id_type',
             'wd_position_id_type', 'wd_country', 'wd_country_id_type', 'wd_usage_type', 'wd_usage_type_type',
             'wd_phone_code', 'wd_phone_device', 'wd_phone_device_type', 'wd_field_birth_date', 'wd_field_national_id',
             'wd_national_id_type', 'wd_national_id_type_type']


def _cols(cr, table):
    cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s", (table,))
    return {r[0] for r in cr.fetchall()}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Conn = env['sapiones.hris.connector'].with_context(active_test=False)
    Code = env['sapiones.hris.code']
    cfg_cols = _cols(cr, 'sapiones_ats_config')

    # ---- 1. kết nối HR ----
    if 'hris_provider' in cfg_cols:
        wd = [f for f in WD_FIELDS if f in cfg_cols]
        extra = ', '.join(['hris_name', 'hris_url', 'hris_token', 'hris_timeout'] + wd)
        cr.execute('SELECT id, company_id, hris_provider, %s FROM sapiones_ats_config' % extra)
        names = [d[0] for d in cr.description]
        for row in cr.fetchall():
            r = dict(zip(names, row))
            cfg = env['sapiones.ats.config'].browse(r['id'])
            if cfg.hris_connector_id or not r['hris_provider'] or r['hris_provider'] == 'none':
                continue
            kind = {'webhook': 'rest', 'workday': 'workday', 'simulate': 'simulate'}.get(r['hris_provider'], 'file')
            label = {'rest': '%s (REST)' % (r['hris_name'] or 'HRIS'), 'workday': 'Workday',
                     'simulate': 'Mô phỏng (demo)'}.get(kind, 'Xuất tệp')
            vals = {'name': label, 'kind': kind, 'company_id': r['company_id'], 'timeout': r['hris_timeout'] or 30}
            if kind == 'rest':
                vals.update({'rest_url': r['hris_url'], 'rest_token': r['hris_token'],
                             'rest_auth': 'bearer' if r['hris_token'] else 'none'})
            for f in wd:
                if r.get(f) not in (None, ''):
                    vals[f] = r[f]
            conn = Conn.search([('name', '=', label), ('company_id', '=', r['company_id'])], limit=1) or Conn.create(vals)
            cfg.hris_connector_id = conn
            _logger.info('ATS: chuyển kết nối HR cũ (%s) thành kết nối #%s', r['hris_provider'], conn.id)

    # ---- 2. mã Workday cũ → ánh xạ mã ----
    wd_conn = Conn.search([('kind', '=', 'workday')], limit=1)
    for table, field, role, key in (('sapiones_store', 'wd_org_id', 'org', 'store_id'),
                                    ('sapiones_store', 'wd_location_id', 'location', 'store_id'),
                                    ('sapiones_recruitment_requisition', 'wd_job_profile_id', 'job_profile', 'requisition_id'),
                                    ('sapiones_recruitment_requisition', 'wd_position_id', 'position', 'requisition_id')):
        if field not in _cols(cr, table):
            continue
        cr.execute("SELECT id, %s FROM %s WHERE coalesce(%s, '') != ''" % (field, table, field))
        rows = cr.fetchall()
        if not rows:
            continue
        if not wd_conn:
            wd_conn = Conn.search([('name', '=', 'Workday (mã đã khai)')], limit=1) or Conn.create(
                {'name': 'Workday (mã đã khai)', 'kind': 'workday', 'active': False})
        for rid, code in rows:
            if not Code.search_count([('connector_id', '=', wd_conn.id), ('role', '=', role), (key, '=', rid)]):
                Code.create({'connector_id': wd_conn.id, 'role': role, key: rid, 'code': code})

    # ---- 3. Facebook Page cũ → fanpage dùng chung ----
    if 'facebook_page_id' in cfg_cols:
        cr.execute("SELECT company_id, facebook_page_id, facebook_page_token FROM sapiones_ats_config "
                   "WHERE coalesce(facebook_page_id, '') != ''")
        Acc = env['sapiones.posting.account'].with_context(active_test=False)
        for company_id, page_id, token in cr.fetchall():
            if not Acc.search_count([('company_id', '=', company_id), ('page_id', '=', page_id)]):
                Acc.create({'name': 'Facebook Page %s' % page_id, 'page_id': page_id, 'page_token': token,
                            'company_id': company_id, 'connected_via': 'manual'})
