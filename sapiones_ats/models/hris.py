# -*- coding: utf-8 -*-
"""Đồng bộ nhân viên mới sang hệ thống HR chính thức — một chiều, chạy nền, có tiến độ.

Gửi qua "Kết nối hệ thống HR" mặc định của công ty (models/hris_connector.py): Workday, SAP SuccessFactors,
REST/Webhook chung, mô phỏng, hoặc chỉ xuất tệp.
"""
import logging

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)


class AtsConfig(models.Model):
    _inherit = 'sapiones.ats.config'

    # ---- nhận việc ----
    offer_valid_days = fields.Integer(string='Link mời nhận việc có hiệu lực (ngày)', default=3)
    purge_after_sync_days = fields.Integer(string='Che dữ liệu nhạy cảm sau khi đồng bộ (ngày)', default=30,
        help='0 = không tự che. Dữ liệu đã nằm trên hệ thống HR chính thức nên không cần giữ bản ở đây.')
    purge_cv_after_sync = fields.Boolean(string='Xoá cả CV khi che dữ liệu', default=True)
    # ---- đồng bộ HR ----
    hris_connector_id = fields.Many2one('sapiones.hris.connector', string='Kết nối hệ thống HR',
        domain="[('company_id', '=', company_id)]",
        help='Kết nối dùng khi đồng bộ nhân viên mới. Quản lý ở Cấu hình › Kết nối hệ thống HR.')
    hris_kind = fields.Selection(related='hris_connector_id.kind', string='Loại hệ thống')

    def _connector(self):
        self.ensure_one()
        return self.hris_connector_id.sudo() if self.hris_connector_id.active else self.env['sapiones.hris.connector']

    def action_open_connector(self):
        self.ensure_one()
        action = {'type': 'ir.actions.act_window', 'res_model': 'sapiones.hris.connector', 'name': _('Kết nối hệ thống HR')}
        if self.hris_connector_id:
            return dict(action, res_id=self.hris_connector_id.id, view_mode='form')
        return dict(action, view_mode='list,form')

    # ---- bảo mật tệp ----
    clamav_host = fields.Char(string='Máy chủ quét virus (clamd)', help='Vd. clamav (tên container) — để trống = không quét.')
    clamav_port = fields.Integer(string='Cổng clamd', default=3310)
    clamav_fail_closed = fields.Boolean(string='Chặn nộp khi máy quét lỗi', default=False,
        help='Bật: máy quét không phản hồi thì từ chối CV. Tắt: vẫn nhận và ghi log.')
    # ---- khác ----
    ai_cv_scoring = fields.Boolean(string='AI chấm CV ở bước sàng lọc (tham khảo)', default=False)
    inactive_user_days = fields.Integer(string='Coi là lâu không đăng nhập sau (ngày)', default=60)


class HrisSyncJob(models.Model):
    _name = 'sapiones.hris.sync.job'
    _description = 'Lượt đồng bộ sang hệ thống HR'
    _order = 'id desc'

    name = fields.Char(string='Lượt', readonly=True, default=lambda self: _('Đồng bộ %s') % fields.Datetime.now())
    user_id = fields.Many2one('res.users', string='Người chạy', readonly=True, default=lambda self: self.env.user)
    connector_id = fields.Many2one('sapiones.hris.connector', string='Kết nối', readonly=True, ondelete='set null')
    provider = fields.Char(string='Hệ thống', readonly=True)
    state = fields.Selection([('queued', 'Đang chờ'), ('running', 'Đang chạy'), ('done', 'Xong')],
                             default='queued', readonly=True, string='Trạng thái')
    line_ids = fields.One2many('sapiones.hris.sync.line', 'job_id', string='Kết quả từng ứng viên', readonly=True)
    total = fields.Integer(compute='_compute_counts', string='Tổng')
    ok_count = fields.Integer(compute='_compute_counts', string='Thành công')
    error_count = fields.Integer(compute='_compute_counts', string='Lỗi')
    skipped_count = fields.Integer(compute='_compute_counts', string='Bỏ qua')
    progress = fields.Float(compute='_compute_counts', string='Tiến độ (%)')

    @api.depends('line_ids.state')
    def _compute_counts(self):
        for j in self:
            states = j.line_ids.mapped('state')
            j.total = len(states)
            j.ok_count = states.count('ok')
            j.error_count = states.count('error')
            j.skipped_count = states.count('skipped')
            j.progress = (len(states) - states.count('pending')) * 100.0 / len(states) if states else 100.0

    def action_run_now(self):
        self._process()
        return True

    def action_retry_errors(self):
        for j in self:
            j.line_ids.filtered(lambda l: l.state == 'error').write({'state': 'pending', 'message': False})
            j.state = 'queued'
        return True

    @api.model
    def _cron_process(self):
        for job in self.search([('state', 'in', ('queued', 'running'))], order='id', limit=5):
            job._process()

    def _process(self):
        for job in self:
            conn = job.connector_id.sudo() or self.env['sapiones.ats.config']._get()._connector()
            job.state = 'running'
            for line in job.line_ids.filtered(lambda l: l.state == 'pending'):
                line._run(conn)
                self.env.cr.commit()            # tiến độ hiện dần trên màn hình
            job.state = 'done'
            self.env['sapiones.ats.audit']._log('sync', job, note=_('%(n)s ứng viên: %(o)s thành công, %(e)s lỗi, %(s)s bỏ qua',
                                                                    n=job.total, o=job.ok_count, e=job.error_count, s=job.skipped_count))


class HrisSyncLine(models.Model):
    _name = 'sapiones.hris.sync.line'
    _description = 'Kết quả đồng bộ từng ứng viên'
    _order = 'id'

    job_id = fields.Many2one('sapiones.hris.sync.job', required=True, ondelete='cascade', index=True)
    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade')
    state = fields.Selection([('pending', 'Đang chờ'), ('ok', 'Thành công'), ('error', 'Lỗi'), ('skipped', 'Bỏ qua')],
                             default='pending', string='Kết quả')
    message = fields.Char(string='Chi tiết')
    external_id = fields.Char(string='Mã trên hệ thống HR')

    def _run(self, conn):
        self.ensure_one()
        c = self.candidate_id.sudo()
        # FR7.6: đã có mã trên hệ thống HR và không đổi gì → không tạo trùng
        if c.external_hris_id and c.sync_status == 'synced':
            self.write({'state': 'skipped', 'message': _('Đã có mã %s, không có thay đổi') % c.external_hris_id,
                        'external_id': c.external_hris_id})
            return
        reasons = c._sync_check()                     # FR7.2 + FR7.4
        if reasons:
            msg = '; '.join(reasons)[:250]
            self.write({'state': 'error', 'message': msg})
            c.with_context(ats_no_resync=True).write({'sync_status': 'error', 'sync_error': msg})
            return
        try:
            if not conn:
                raise UserError(_('Chưa chọn kết nối hệ thống HR — dùng "Xuất tệp" để nhập tay.'))
            ext, note = conn._push(c)
        except Exception as e:                         # lỗi gọi API: ghi lại, cho thử lại (FR7.7)
            msg = str(e)[:250]
            _logger.info('ATS sync lỗi (#%s): %s', c.id, msg)
            self.write({'state': 'error', 'message': msg})
            c.with_context(ats_no_resync=True).write({'sync_status': 'error', 'sync_error': msg})
            return
        self.write({'state': 'ok', 'external_id': ext, 'message': note})
        c.with_context(ats_no_resync=True).write({'sync_status': 'synced', 'external_hris_id': ext,
                                                   'sync_error': False, 'synced_at': fields.Datetime.now()})
        c.message_post(body=_('Đã đồng bộ sang %(h)s — mã %(e)s', h=conn.name or 'hệ thống HR', e=ext))
