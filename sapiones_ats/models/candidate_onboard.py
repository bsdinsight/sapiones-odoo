# -*- coding: utf-8 -*-
"""Đợt C trên ứng viên: cửa hàng (ưu tiên tối đa 3, chuyển cửa hàng), mời nhận việc, đồng bộ hệ thống HR,
mốc thời gian cho báo cáo, nhật ký xuất dữ liệu, AI chấm CV ở bước sàng lọc."""
import base64
import logging
import secrets
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

from .ai_client import AiError, call_ai, cv_parts, parse_json
from .interview import _plain

_logger = logging.getLogger(__name__)

SYNC_STATES = [('not_synced', 'Chưa đồng bộ'), ('synced', 'Đã đồng bộ'), ('error', 'Lỗi đồng bộ'),
               ('resync', 'Cần đồng bộ lại')]
# Đổi các trường này sau khi đã đồng bộ → đánh dấu "Cần đồng bộ lại" (FR7.7).
RESYNC_FIELDS = {'name', 'phone', 'email', 'onboard_date', 'store_id', 'vn_id_card'}


class CandidateStorePref(models.Model):
    _name = 'sapiones.candidate.store.pref'
    _description = 'Cửa hàng ứng viên chọn (theo thứ tự ưu tiên)'
    _order = 'priority, id'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade', index=True)
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng', required=True, ondelete='restrict')
    priority = fields.Integer(string='Ưu tiên', default=1)


class CandidateTransfer(models.Model):
    _name = 'sapiones.candidate.transfer'
    _description = 'Lịch sử chuyển cửa hàng'
    _order = 'create_date desc, id desc'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade', index=True)
    from_store_id = fields.Many2one('sapiones.store', string='Từ cửa hàng', readonly=True)
    to_store_id = fields.Many2one('sapiones.store', string='Sang cửa hàng', readonly=True)
    user_id = fields.Many2one('res.users', string='Người chuyển', readonly=True, default=lambda self: self.env.user)
    note = fields.Char(string='Ghi chú', readonly=True)
    create_date = fields.Datetime(string='Thời điểm', readonly=True)


class SapionesCandidate(models.Model):
    _inherit = 'sapiones.candidate'

    # Cửa hàng trưởng không có quyền đọc hồ sơ nhân viên → ẩn trường này với họ.
    employee_id = fields.Many2one(groups='hr.group_hr_user')
    expected_salary = fields.Monetary(groups='hr.group_hr_user')
    proposed_salary = fields.Monetary(groups='hr.group_hr_user')

    # ---------- cửa hàng ----------
    store_pref_ids = fields.One2many('sapiones.candidate.store.pref', 'candidate_id', string='Cửa hàng ứng viên chọn')
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng', tracking=True, index=True)
    region_id = fields.Many2one(related='store_id.region_id', store=True, string='Vùng', index=True)
    employment_type = fields.Selection(related='requisition_id.employment_type', store=True, string='Loại hình')
    transfer_ids = fields.One2many('sapiones.candidate.transfer', 'candidate_id', string='Lịch sử chuyển cửa hàng')

    # ---------- mốc cho báo cáo ----------
    passed_date = fields.Date(string='Ngày đậu phỏng vấn', readonly=True, copy=False,
                              help='Tính vào số đậu của tháng. Xoá khi ứng viên từ chối / không đến nhận việc.')
    days_to_onboard = fields.Float(string='Số ngày từ nộp hồ sơ đến chờ nhận việc', readonly=True, aggregator='avg')
    interview_result = fields.Selection([('pass', 'Đậu'), ('fail', 'Trượt')], string='Kết quả phỏng vấn',
                                        compute='_compute_interview_result', store=True)

    # ---------- mời nhận việc ----------
    onboard_date = fields.Date(string='Ngày nhận việc', tracking=True, copy=False)
    offer_state = fields.Selection([
        ('none', 'Chưa mời'), ('sent', 'Đã gửi thư mời'), ('accepted', 'Đã đồng ý'),
        ('declined', 'Từ chối'), ('expired', 'Hết hạn'),
    ], string='Mời nhận việc', default='none', readonly=True, copy=False, tracking=True)
    offer_token = fields.Char(readonly=True, copy=False, index=True, groups='hr.group_hr_user')
    offer_expires_at = fields.Datetime(string='Link hết hạn lúc', readonly=True, copy=False)
    offer_sent_at = fields.Datetime(string='Gửi thư mời lúc', readonly=True, copy=False)
    offer_responded_at = fields.Datetime(string='Ứng viên phản hồi lúc', readonly=True, copy=False)
    offer_decline_reason = fields.Char(string='Lý do từ chối nhận việc', readonly=True, copy=False)
    onboard_value_ids = fields.One2many('sapiones.onboard.value', 'candidate_id', string='Thông tin nhận việc',
                                        groups='hr.group_hr_user')
    onboard_complete = fields.Boolean(string='Đủ thông tin nhận việc', compute='_compute_onboard_complete', store=True)

    # ---------- đồng bộ hệ thống HR (Workday...) ----------
    sync_status = fields.Selection(SYNC_STATES, string='Đồng bộ HR', readonly=True, copy=False, index=True)
    external_hris_id = fields.Char(string='Mã trên hệ thống HR', readonly=True, copy=False, index=True)
    sync_error = fields.Char(string='Lỗi đồng bộ', readonly=True, copy=False)
    synced_at = fields.Datetime(string='Đồng bộ lúc', readonly=True, copy=False)
    sensitive_purged_at = fields.Datetime(string='Đã che dữ liệu nhạy cảm lúc', readonly=True, copy=False)

    # ---------- AI chấm CV ở bước sàng lọc (tham khảo) ----------
    ai_cv_state = fields.Selection([('none', '—'), ('pending', 'Đang chờ AI'), ('done', 'Đã chấm'),
                                    ('error', 'Lỗi')], string='AI chấm CV', default='none', readonly=True, copy=False)
    ai_cv_score = fields.Integer(string='Điểm CV (AI, 0–100)', readonly=True, copy=False, aggregator='avg')
    ai_cv_summary = fields.Text(string='AI nhận xét CV', readonly=True, copy=False)

    # ===================================================================
    @api.depends('interview_ids.decision')
    def _compute_interview_result(self):
        for c in self:
            last = c.interview_ids.filtered('decision').sorted('decided_at', reverse=True)[:1]
            c.interview_result = last.decision or False

    @api.depends('onboard_value_ids.value_store', 'onboard_value_ids.field_id')
    def _compute_onboard_complete(self):
        required = self.env['sapiones.onboard.field'].sudo().search([('required', '=', True)])
        for c in self:
            filled = c.sudo().onboard_value_ids.filtered('value_store').field_id
            c.onboard_complete = bool(c.sudo().onboard_value_ids) and not (required - filled)

    def _default_interviewer(self):
        self.ensure_one()
        return self.store_id.manager_ids[:1] or self.requisition_id.interviewer_ids[:1] or self.env.user

    # ===================================================================
    # Trạng thái → mốc báo cáo
    # ===================================================================
    def _on_status_changed(self, old):
        super()._on_status_changed(old)
        today = fields.Date.context_today(self)
        for c in self:
            if c.ats_status == 'interview_passed':
                c.passed_date = today
            elif c.ats_status == 'declined':
                c.passed_date = False                 # BRD: bỏ khỏi số đậu của tháng
            if c.ats_status == 'wait_onboard':
                c.days_to_onboard = (fields.Datetime.now() - c.create_date).total_seconds() / 86400.0
                if not c.sync_status or c.sync_status == 'synced':
                    c.sync_status = 'resync' if c.external_hris_id else 'not_synced'

    def write(self, vals):
        res = super().write(vals)
        if RESYNC_FIELDS & set(vals) and not self.env.context.get('ats_no_resync'):
            self.filtered(lambda c: c.sync_status == 'synced').with_context(ats_no_resync=True).write(
                {'sync_status': 'resync'})
        return res

    # ===================================================================
    # Cửa hàng
    # ===================================================================
    def _set_store_prefs(self, stores):
        """stores: recordset theo thứ tự ưu tiên (tối đa 3). Cửa hàng phân công = ưu tiên 1."""
        self.ensure_one()
        stores = stores[:3]
        self.store_pref_ids.unlink()
        self.env['sapiones.candidate.store.pref'].sudo().create(
            [{'candidate_id': self.id, 'store_id': s.id, 'priority': i + 1} for i, s in enumerate(stores)])
        if stores and not self.store_id:
            self.store_id = stores[0].id

    def action_open_transfer(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_('Chỉ HR được chuyển ứng viên giữa cửa hàng.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Chuyển cửa hàng'), 'res_model': 'sapiones.candidate.transfer.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_candidate_ids': self.ids},
        }

    def _transfer_to(self, store, note=None):
        """Chuyển trọn hồ sơ (CV, câu trả lời, lịch, điểm, ghi chú đều nằm trên ứng viên nên đi theo).
        Cửa hàng trưởng cũ mất quyền xem nhờ quy tắc theo cửa hàng; số đậu trong tháng tính theo cửa hàng mới."""
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_('Chỉ HR được chuyển ứng viên giữa cửa hàng.'))
        for c in self:
            if c.store_id == store:
                continue
            old = c.store_id
            # Lịch đang hẹn với cửa hàng trưởng cũ → huỷ (có email báo), ứng viên về "Chờ xếp lịch" ở cửa hàng mới.
            for iv in c.interview_ids.filtered(lambda i: i.state == 'scheduled'):
                if iv.interviewer_id not in store.manager_ids:
                    iv.action_cancel(notify=True)
            c.store_id = store.id
            self.env['sapiones.candidate.transfer'].sudo().create(
                {'candidate_id': c.id, 'from_store_id': old.id or False, 'to_store_id': store.id, 'note': note or False})
            self.env['sapiones.ats.audit']._log('transfer', c, old.display_name or '—', store.display_name, note)
            c.message_post(body=_('Chuyển từ <b>%(a)s</b> sang <b>%(b)s</b>', a=old.display_name or '—', b=store.display_name))

    # ===================================================================
    # Mời nhận việc (FR6)
    # ===================================================================
    def action_open_onboard_date(self):
        return {
            'type': 'ir.actions.act_window', 'name': _('Đặt ngày nhận việc'), 'res_model': 'sapiones.onboard.date.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_candidate_ids': self.ids},
        }

    def action_send_offer(self):
        cfg = self.env['sapiones.ats.config']._get()
        problems = []
        for c in self:
            if c.ats_status != 'interview_passed':
                problems.append(_('%s: chưa ở trạng thái Đậu phỏng vấn') % c.name)
            elif not c.onboard_date:
                problems.append(_('%s: chưa có ngày nhận việc') % c.name)
            elif not c.email:
                problems.append(_('%s: chưa có email') % c.name)
        if problems:
            raise UserError(_('Không gửi được thư mời nhận việc:\n%s') % '\n'.join(problems))
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for c in self:
            token = secrets.token_urlsafe(24)
            c.sudo().write({
                'offer_token': token, 'offer_state': 'sent', 'offer_sent_at': fields.Datetime.now(),
                'offer_expires_at': fields.Datetime.now() + timedelta(days=cfg.offer_valid_days or 3),
                'offer_responded_at': False, 'offer_decline_reason': False,
            })
            tmpl = self.env.ref('sapiones_ats.mail_template_offer')
            tmpl.sudo().with_context(offer_url='%s/nhan-viec/%s' % (base, token)).send_mail(c.id, force_send=False)
            c.message_post(body=_('Đã gửi thư mời nhận việc (link hết hạn %s).') % c.offer_expires_at,
                           message_type='notification')
            self.env['sapiones.ats.audit']._log('offer', c, note=_('Gửi thư mời nhận việc'))
        return True

    @api.model
    def _offer_by_token(self, token):
        c = self.sudo().search([('offer_token', '=', token)], limit=1) if token else self.browse()
        if not c:
            return c, 'invalid'
        if c.offer_state == 'sent' and c.offer_expires_at and c.offer_expires_at < fields.Datetime.now():
            c.offer_state = 'expired'
        return c, c.offer_state

    def _offer_accept(self, raw_values):
        """raw_values: {field_id: text}. Trả về dict lỗi {field_id: message} (rỗng = thành công)."""
        self.ensure_one()
        fields_ = self.env['sapiones.onboard.field'].sudo().search([])
        errors, clean = {}, {}
        for f in fields_:
            v, err = f._validate(raw_values.get(f.id))
            if err:
                errors[f.id] = err
            clean[f] = v
        if errors:
            return errors
        Val = self.env['sapiones.onboard.value'].sudo()
        for f, v in clean.items():
            Val._set(self, f, v)
        self.sudo().write({'offer_state': 'accepted', 'offer_responded_at': fields.Datetime.now(),
                           'sensitive_purged_at': False})
        self.sudo()._set_status('wait_onboard', note=_('Ứng viên đồng ý nhận việc và đã nhập thông tin'))
        if self.sync_status == 'synced':
            self.sudo().with_context(ats_no_resync=True).write({'sync_status': 'resync'})
        return {}

    def _offer_decline(self, reason):
        self.ensure_one()
        self.sudo().write({'offer_state': 'declined', 'offer_responded_at': fields.Datetime.now(),
                           'offer_decline_reason': (reason or '')[:250]})
        self.sudo()._set_status('declined', note=_('Ứng viên từ chối nhận việc: %s') % (reason or '—'))

    def action_no_join(self):
        """HR ghi nhận ứng viên không đến nhận việc → bỏ khỏi số đậu."""
        for c in self:
            c._set_status('declined', note=_('Không đến nhận việc'))
            self.env['sapiones.ats.audit']._log('offer', c, note=_('Không đến nhận việc'))

    @api.model
    def _cron_offer_expire(self):
        expired = self.sudo().search([('offer_state', '=', 'sent'), ('offer_expires_at', '<', fields.Datetime.now())])
        expired.write({'offer_state': 'expired'})

    # ===================================================================
    # Đồng bộ (FR7) + xoá / che sau đồng bộ (NFR dữ liệu cá nhân)
    # ===================================================================
    def _sync_check(self):
        """Lý do chưa đủ điều kiện đồng bộ (FR7.2, FR7.4), rỗng = đủ."""
        self.ensure_one()
        reasons = []
        if self.ats_status != 'wait_onboard':
            reasons.append(_('chưa ở trạng thái Chờ nhận việc'))
        if self.offer_state != 'accepted':
            reasons.append(_('chưa xác nhận thông tin nhận việc'))
        if not self.onboard_date:
            reasons.append(_('chưa có ngày nhận việc'))
        if self.sensitive_purged_at:
            reasons.append(_('dữ liệu nhạy cảm đã được che sau lần đồng bộ trước'))
        for f in self.env['sapiones.onboard.field'].sudo().search([]):
            val = self.sudo().onboard_value_ids.filtered(lambda v: v.field_id == f)
            _v, err = f._validate(val._plain() if val else '')
            if err:
                reasons.append(err)
        return reasons

    def action_open_sync(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_('Chỉ HR được đồng bộ sang hệ thống HR.'))
        return {
            'type': 'ir.actions.act_window', 'name': _('Đồng bộ sang hệ thống HR'), 'res_model': 'sapiones.hris.sync.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_candidate_ids': self.ids},
        }

    @api.model
    def _cron_purge_after_sync(self):
        cfg = self.env['sapiones.ats.config']._get()
        if not cfg.purge_after_sync_days:
            return
        limit = fields.Datetime.now() - timedelta(days=cfg.purge_after_sync_days)
        todo = self.sudo().search([('sync_status', '=', 'synced'), ('synced_at', '<', limit),
                                   ('sensitive_purged_at', '=', False)], limit=500)
        for c in todo:
            for v in c.onboard_value_ids.filtered('sensitive'):
                v.value_store = False
            vals = {'sensitive_purged_at': fields.Datetime.now(), 'vn_id_card': False}
            if cfg.purge_cv_after_sync:
                vals.update({'cv': False, 'cv_filename': False})
            c.with_context(ats_no_resync=True).write(vals)
            self.env['sapiones.ats.audit']._log('purge', c, note=_('Che dữ liệu nhạy cảm sau đồng bộ (%s ngày)')
                                                % cfg.purge_after_sync_days)

    # ===================================================================
    # Nhật ký xuất dữ liệu (FR8.2) — áp cho mọi lần "Xuất" từ danh sách
    # ===================================================================
    def export_data(self, fields_to_export):
        res = super().export_data(fields_to_export)
        self.env['sapiones.ats.audit']._log(
            'export', None, note=_('Xuất %(n)s ứng viên — cột: %(f)s', n=len(self), f=', '.join(fields_to_export)[:900]))
        return res

    # ===================================================================
    # AI chấm CV ở bước sàng lọc — chỉ tham khảo, không đổi kết quả sàng lọc tự động
    # ===================================================================
    def _run_screening(self, answers):
        res = super()._run_screening(answers)
        cfg = self.env['sapiones.ats.config']._get(self.company_id)
        if cfg.ai_cv_scoring and cfg._ai_ready() and self.consent_ai and self.cv:
            self.ai_cv_state = 'pending'
        return res

    def _ai_score_cv(self):
        self.ensure_one()
        cfg = self.env['sapiones.ats.config']._get(self.company_id)
        text, attachment = cv_parts(base64.b64decode(self.cv) if self.cv else b'', self.cv_filename)
        if not text.strip() and not attachment:
            self.write({'ai_cv_state': 'error', 'ai_cv_summary': _('Không đọc được CV.')})
            return
        system = ('Bạn là trợ lý tuyển dụng, đánh giá mức phù hợp của CV với vị trí, viết tiếng Việt, khách quan. '
                  'Không xét các chủ đề nhạy cảm: %s. Chỉ trả về một object JSON.' % ', '.join(cfg._prohibited()))
        prompt = ('Vị trí: %s\nMô tả công việc: %s\n\nChấm mức phù hợp của CV với vị trí trên thang 0–100 dựa trên kinh '
                  'nghiệm, kỹ năng liên quan. Trả về {"score": <0-100>, "summary": "2 câu", "highlights": ["..."]}.\n\nCV:\n%s'
                  ) % (self.job_title or '', _plain(self.requisition_id.job_description)[:1500] or '(không có)',
                       text.strip() or '(CV đính kèm dạng tệp)')
        data = parse_json(call_ai(self.env, self, 'screen_cv', system, prompt, attachment=attachment))
        score = max(0, min(100, int(float(data.get('score') or 0))))
        hl = '\n'.join('• %s' % h for h in data.get('highlights') or [])
        self.write({'ai_cv_state': 'done', 'ai_cv_score': score,
                    'ai_cv_summary': ((data.get('summary') or '') + ('\n' + hl if hl else '')).strip()})

    @api.model
    def _cron_ai_questions(self):
        super()._cron_ai_questions()
        for c in self.sudo().search([('ai_cv_state', '=', 'pending')], limit=20, order='id'):
            try:
                c._ai_score_cv()
            except AiError as e:
                c.write({'ai_cv_state': 'error', 'ai_cv_summary': str(e)[:250]})
            self.env.cr.commit()


class SapionesRequisition(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    store_ids = fields.Many2many('sapiones.store', 'sapiones_requisition_store_rel', 'requisition_id', 'store_id',
                                 string='Tuyển cho cửa hàng',
                                 help='Ứng viên chọn tối đa 3 cửa hàng trong danh sách này. Để trống = mọi cửa hàng.')
    employment_type = fields.Selection([('full_time', 'Toàn thời gian'), ('part_time', 'Bán thời gian')],
                                       string='Loại hình', default='full_time')
    fb_post_id = fields.Char(string='Mã bài đăng Facebook', readonly=True, copy=False)
    fb_posted_at = fields.Datetime(string='Đăng Facebook lúc', readonly=True, copy=False)

    def _apply_stores(self):
        self.ensure_one()
        return self.store_ids.filtered('active') or self.env['sapiones.store'].sudo().search([])

    def _fb_message(self):
        """Nội dung bài đăng fanpage; {link} được thay bằng link ứng tuyển mang mã kênh của từng trang."""
        self.ensure_one()
        salary = ''
        if self.salary_min or self.salary_max:
            salary = '\n💰 Lương: %s%s đ' % ('{:,.0f}'.format(self.salary_min).replace(',', '.') if self.salary_min else '',
                                            (' – ' + '{:,.0f}'.format(self.salary_max).replace(',', '.')) if self.salary_max else '')
        return '📢 %s TUYỂN DỤNG: %s%s%s\n\n%s\n\n👉 Ứng tuyển nhanh trên điện thoại: {link}' % (
            (self.company_id.name or '').upper(), self.job_title, ('\n📍 ' + self.work_location) if self.work_location else '',
            salary, _plain(self.job_description)[:1200])

    def _fb_accounts(self):
        self.ensure_one()
        return (self.posting_account_ids or self.env['sapiones.posting.account']._suggest(self)).filtered('active')

    def action_post_facebook(self):
        """Đăng tin lên các fanpage đã chọn (hoặc gợi ý). Nhóm Facebook không đăng tự động được
        (Meta đã khoá Groups API) — dùng bộ "Nội dung đăng MXH" để dán tay."""
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_('Chỉ đăng tin cho yêu cầu tuyển dụng đã duyệt.'))
        if not self._fb_accounts():
            raise UserError(_('Chưa có fanpage nào — gắn ở Cấu hình › Fanpage tuyển dụng.'))
        self._distribute()
        return True
