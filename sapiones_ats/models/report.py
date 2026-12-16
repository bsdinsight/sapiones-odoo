# -*- coding: utf-8 -*-
"""Báo cáo tuyển dụng (BRD FR9) — view SQL, xem bằng pivot/biểu đồ, xuất Excel; phạm vi theo quyền
(HR theo vùng, cửa hàng trưởng theo cửa hàng) nhờ quy tắc áp lên cửa hàng của từng dòng."""
from odoo import api, fields, models, tools

from .candidate import ATS_STATUSES


class AtsReportStep(models.Model):
    """FR9.4 — thời gian xử lý từng bước: mỗi dòng = một lần ứng viên ở một trạng thái."""
    _name = 'sapiones.ats.report.step'
    _description = 'Báo cáo thời gian xử lý từng bước'
    _auto = False
    _order = 'entered_at desc'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', readonly=True)
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng', readonly=True)
    region_id = fields.Many2one('sapiones.store.region', string='Vùng', readonly=True)
    job_title = fields.Char(string='Vị trí', readonly=True)
    employment_type = fields.Selection([('full_time', 'Toàn thời gian'), ('part_time', 'Bán thời gian')],
                                       string='Loại hình', readonly=True)
    source_channel_id = fields.Many2one('sapiones.apply.channel', string='Kênh', readonly=True)
    step = fields.Selection(ATS_STATUSES, string='Bước', readonly=True)
    entered_at = fields.Datetime(string='Vào bước lúc', readonly=True)
    left_at = fields.Datetime(string='Rời bước lúc', readonly=True)
    duration_days = fields.Float(string='Số ngày ở bước', readonly=True, aggregator='avg')
    is_open = fields.Boolean(string='Đang ở bước này', readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT l.id, l.candidate_id, c.store_id, s.region_id, c.job_title, c.employment_type,
                       c.source_channel_id, l.to_status AS step, l.create_date AS entered_at,
                       LEAD(l.create_date) OVER w AS left_at,
                       EXTRACT(EPOCH FROM (COALESCE(LEAD(l.create_date) OVER w, (now() AT TIME ZONE 'UTC'))
                                           - l.create_date)) / 86400.0 AS duration_days,
                       LEAD(l.create_date) OVER w IS NULL AS is_open
                FROM sapiones_candidate_status_log l
                JOIN sapiones_candidate c ON c.id = l.candidate_id
                LEFT JOIN sapiones_store s ON s.id = c.store_id
                WHERE c.anonymized_at IS NULL
                WINDOW w AS (PARTITION BY l.candidate_id ORDER BY l.create_date, l.id)
            )""" % self._table)


class AtsReportHeadcount(models.Model):
    """FR9.5 — chỉ tiêu tháng: chỉ tiêu, đậu, nhận việc, tỷ lệ đạt."""
    _name = 'sapiones.ats.report.headcount'
    _description = 'Báo cáo chỉ tiêu tuyển dụng theo tháng'
    _auto = False
    _order = 'month desc, store_id'

    month = fields.Date(string='Tháng', readonly=True)
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng', readonly=True)
    region_id = fields.Many2one('sapiones.store.region', string='Vùng', readonly=True)
    job_title = fields.Char(string='Vị trí', readonly=True)
    employment_type = fields.Selection([('full_time', 'Toàn thời gian'), ('part_time', 'Bán thời gian')],
                                       string='Loại hình', readonly=True)
    target = fields.Integer(string='Chỉ tiêu', readonly=True)
    passed = fields.Integer(string='Đậu', readonly=True)
    onboarded = fields.Integer(string='Đã nhận việc', readonly=True)
    rate_passed = fields.Float(string='% đậu / chỉ tiêu', readonly=True, aggregator=False)
    rate_onboarded = fields.Float(string='% nhận việc / chỉ tiêu', readonly=True, aggregator=False)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                WITH t AS (
                    SELECT month, store_id, COALESCE(job_title, '') AS job_title, employment_type, SUM(target) AS target
                    FROM sapiones_headcount_target GROUP BY 1, 2, 3, 4),
                p AS (
                    SELECT date_trunc('month', passed_date)::date AS month, store_id, COALESCE(job_title, '') AS job_title,
                           employment_type, COUNT(*) AS passed
                    FROM sapiones_candidate WHERE passed_date IS NOT NULL AND store_id IS NOT NULL GROUP BY 1, 2, 3, 4),
                o AS (
                    SELECT date_trunc('month', onboard_date)::date AS month, store_id, COALESCE(job_title, '') AS job_title,
                           employment_type, COUNT(*) AS onboarded
                    FROM sapiones_candidate
                    WHERE ats_status = 'wait_onboard' AND onboard_date <= CURRENT_DATE AND store_id IS NOT NULL
                    GROUP BY 1, 2, 3, 4),
                k AS (SELECT month, store_id, job_title, employment_type FROM t
                      UNION SELECT month, store_id, job_title, employment_type FROM p
                      UNION SELECT month, store_id, job_title, employment_type FROM o)
                SELECT row_number() OVER (ORDER BY k.month, k.store_id, k.job_title) AS id,
                       k.month, k.store_id, s.region_id, NULLIF(k.job_title, '') AS job_title, k.employment_type,
                       COALESCE(t.target, 0) AS target, COALESCE(p.passed, 0) AS passed,
                       COALESCE(o.onboarded, 0) AS onboarded,
                       CASE WHEN COALESCE(t.target, 0) > 0 THEN COALESCE(p.passed, 0) * 100.0 / t.target END AS rate_passed,
                       CASE WHEN COALESCE(t.target, 0) > 0 THEN COALESCE(o.onboarded, 0) * 100.0 / t.target END AS rate_onboarded
                FROM k
                JOIN sapiones_store s ON s.id = k.store_id
                LEFT JOIN t ON t.month = k.month AND t.store_id = k.store_id AND t.job_title = k.job_title
                           AND t.employment_type IS NOT DISTINCT FROM k.employment_type
                LEFT JOIN p ON p.month = k.month AND p.store_id = k.store_id AND p.job_title = k.job_title
                           AND p.employment_type IS NOT DISTINCT FROM k.employment_type
                LEFT JOIN o ON o.month = k.month AND o.store_id = k.store_id AND o.job_title = k.job_title
                           AND o.employment_type IS NOT DISTINCT FROM k.employment_type
            )""" % self._table)


class SapionesInterview(models.Model):
    _inherit = 'sapiones.interview'

    store_id = fields.Many2one(related='candidate_id.store_id', store=True, string='Cửa hàng', index=True)
    region_id = fields.Many2one(related='candidate_id.region_id', store=True, string='Vùng')
