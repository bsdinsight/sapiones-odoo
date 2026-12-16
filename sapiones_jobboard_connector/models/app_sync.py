"""Đẩy mục lục hồ sơ lên sàn cho app ứng viên.

Chỉ đẩy TÓM TẮT: vị trí, ngày nộp, trạng thái hiển thị, lịch phỏng vấn AI (kèm token phỏng vấn để app vào đúng
buổi). Không đẩy CV, điểm, tóm tắt AI hay ghi chú HR. Đánh dấu "cần đồng bộ" rồi cron đẩy (thử lại khi sàn lỗi).
Đặc tả: sapiones/docs/tai_lieu_du_an/ung_vien_tren_app_dac_ta_api.md, mục 3 và 5.1.
"""
import logging

from odoo import api, fields, models
from odoo.addons.sapiones_ats.models.outbound import outbound_allowed

_logger = logging.getLogger(__name__)

AI_OPEN = ('sent', 'in_progress')
BATCH = 100

APP_STATUSES = [('received', 'Đã nhận'), ('invited', 'Mời phỏng vấn trực tiếp'), ('rejected', 'Không phù hợp'),
                ('hired', 'Đã tuyển')]
# Mặc định (sửa được ở Cấu hình › Ánh xạ trạng thái app ứng viên)
DEFAULT_MAP = {
    'submitted': 'received', 'hr_review': 'received', 'wait_schedule': 'received', 'on_hold': 'received',
    'interview_scheduled': 'invited', 'no_show': 'invited', 'interview_passed': 'invited',
    'screen_failed': 'rejected', 'interview_failed': 'rejected', 'declined': 'rejected',
    'wait_onboard': 'hired',
}


def app_status(cand, mapping=None):
    """Trạng thái hiển thị trên app = bảng ánh xạ trạng thái ATS, phủ thêm phỏng vấn AI:
    Không phù hợp / Đã tuyển luôn thắng; đang hẹn AI → Hẹn phỏng vấn AI; rồi Mời trực tiếp; rồi AI lỡ hẹn / đã làm."""
    mapping = mapping if mapping is not None else cand.env['sapiones.jobboard.status.map']._mapping()
    st, ps = mapping.get(cand.ats_status, 'received'), cand.prescreen_id
    if st in ('rejected', 'hired'):
        return st
    if ps and ps.state in AI_OPEN:
        return 'ai_scheduled'
    if st == 'invited':
        return 'invited'
    if ps and ps.state == 'expired':
        return 'ai_expired'
    if ps and ps.state == 'done':
        return 'ai_done'
    return st


class JobboardStatusMap(models.Model):
    _name = 'sapiones.jobboard.status.map'
    _description = 'Ánh xạ trạng thái ATS → trạng thái trên app ứng viên'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    ats_status = fields.Selection(lambda self: self.env['sapiones.candidate']._fields['ats_status'].selection,
                                  string='Trạng thái trong ATS', required=True)
    app_status = fields.Selection(APP_STATUSES, string='Ứng viên thấy trên app', required=True)

    _uniq = models.Constraint('unique(ats_status)', 'Mỗi trạng thái ATS chỉ ánh xạ một lần.')

    @api.model
    def _mapping(self):
        m = dict(DEFAULT_MAP)
        m.update({r.ats_status: r.app_status for r in self.sudo().search([])})
        return m

    @api.model
    def _ensure_defaults(self):
        have = set(self.sudo().search([]).mapped('ats_status'))
        sel = [k for k, _l in self.env['sapiones.candidate']._fields['ats_status'].selection]
        self.sudo().create([{'ats_status': k, 'app_status': DEFAULT_MAP.get(k, 'received'), 'sequence': i}
                            for i, k in enumerate(sel) if k not in have])

    def write(self, vals):
        res = super().write(vals)
        if 'app_status' in vals:   # đổi ánh xạ → đẩy lại các hồ sơ đang ở trạng thái đó
            self.env['sapiones.candidate'].sudo().search(
                [('ats_status', 'in', self.mapped('ats_status'))])._jb_app_sync()
        return res


class JobboardConnectorApp(models.Model):
    _inherit = 'sapiones.jobboard.connector'

    app_sync_enabled = fields.Boolean(string='Hiện hồ sơ trên app ứng viên', default=True,
                                      help='Đẩy tóm tắt hồ sơ (vị trí, trạng thái, lịch phỏng vấn AI) lên sàn để ứng '
                                           'viên xem trong app Sapiones. Không đẩy CV, điểm hay ghi chú nội bộ.')
    last_app_sync = fields.Datetime(string='Lần đẩy mục lục gần nhất', readonly=True)

    @api.model
    def _cron_app_sync(self):
        conn = self._get()
        if not conn.app_sync_enabled or not conn.org_token or not outbound_allowed(self.env, 'jobboard'):
            return 0
        Cand = self.env['sapiones.candidate'].sudo()
        todo = Cand.search([('jb_app_dirty', '=', True)], limit=BATCH)
        if not todo:
            return 0
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        mapping = self.env['sapiones.jobboard.status.map']._mapping()
        items = [c._jb_app_item(base, mapping) for c in todo]
        r = conn._api('POST', '/api/connector/applications/upsert', {'items': items}, token=conn.org_token)
        if r.status_code == 401:
            conn.org_token = False
            r = conn._api('POST', '/api/connector/applications/upsert', {'items': items}, token=conn._ensure_token())
        if r.status_code != 200:
            _logger.warning('Job board: đẩy mục lục thất bại (%s), sẽ thử lại.', r.status_code)
            return 0
        todo.write({'jb_app_dirty': False})
        conn.last_app_sync = fields.Datetime.now()
        if len(todo) == BATCH:
            self.env.ref('sapiones_jobboard_connector.cron_jobboard_app_sync')._trigger()
        return len(todo)


class CandidateAppSync(models.Model):
    _inherit = 'sapiones.candidate'

    jb_app_dirty = fields.Boolean(string='Chờ đẩy lên app ứng viên', copy=False, index=True)

    def _jb_app_item(self, base=None, mapping=None):
        self.ensure_one()
        if base is None:
            base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        ps = self.prescreen_id.sudo()
        ai = None
        if ps and ps.state != 'cancelled':
            ai = {'state': ps.state, 'window_start': _iso(ps.window_start), 'window_end': _iso(ps.window_end),
                  'prep_note': ps.prep_note or ''}
            if ps.state in AI_OPEN + ('expired',):   # lỡ hẹn: giữ token để app xin hẹn lại đúng buổi
                ai.update({'base_url': base, 'token': ps.token})
        inv = self._current_invite()
        status = app_status(self, mapping)
        return {
            'source_ref': 'cand-%s' % self.id,
            'email': self.email or '', 'phone': self.phone or '',
            'name': self.name or '',
            'job_title': self.job_title or '',
            'applied_at': _iso(self.create_date),
            'status': status,
            'ai': ai,
            'base_url': base,
            # hồ sơ đã đóng (không phù hợp / đã tuyển): thu hồi quyền gọi về, mã cũ hết hiệu lực
            'candidate_token': self._app_token() if status not in ('rejected', 'hired') else self._revoke_app_token(),
            'jb_application_id': self.jb_application_id or None,
            'invite': inv._invite_dict() if inv and status == 'invited' else None,
            'reschedule': ps._reschedule_dict() if ps else None,
        }

    def _jb_pv_url(self, prescreen):
        """Link chung tuyendung.sapiones.com/pv/<ticket> cho email mời. Sàn lỗi → False (dùng link cũ)."""
        conn = self.env['sapiones.jobboard.connector'].sudo()._get()
        if not (conn.app_sync_enabled and conn.org_token):
            return False
        try:
            r = conn._api('POST', '/api/connector/pv-links', self._jb_app_item(), token=conn.org_token, timeout=10)
            if r.status_code == 200:
                return r.json().get('url') or False
        except Exception:
            _logger.warning('Job board: lấy link chung lỗi, dùng link cũ.')
        return False

    def _jb_app_sync(self):
        # hồ sơ nhập từ nguồn ngoài chưa đồng ý: không đưa lên app (Luật 91/2025 Đ11, Đ25)
        cands = self.filtered(lambda c: (c.email or c.phone) and c.import_consent_state not in ('pending', 'refused', 'expired'))
        if not cands:
            return False
        cands.sudo().write({'jb_app_dirty': True})
        cron = self.env.ref('sapiones_jobboard_connector.cron_jobboard_app_sync', raise_if_not_found=False)
        if cron:
            cron._trigger()
        return True

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        recs._jb_app_sync()
        return recs

    def write(self, vals):
        res = super().write(vals)
        if {'ats_status', 'job_title', 'email', 'phone', 'prescreen_id'} & set(vals) and 'jb_app_dirty' not in vals:
            self._jb_app_sync()
        return res

    def unlink(self):
        refs = ['cand-%s' % c.id for c in self if c.email or c.phone]
        res = super().unlink()
        conn = self.env['sapiones.jobboard.connector'].sudo()._get()
        if refs and conn.app_sync_enabled and conn.org_token:
            for ref in refs:
                try:
                    conn._api('POST', '/api/connector/applications/%s/remove' % ref, {}, token=conn.org_token, timeout=10)
                except Exception:
                    _logger.warning('Job board: gỡ mục lục lỗi, bỏ qua.')
        return res


def _iso(d):
    return (d.isoformat() + 'Z') if d else None
