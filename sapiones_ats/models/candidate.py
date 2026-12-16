# -*- coding: utf-8 -*-
import logging
import re
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# 11 trạng thái theo vòng đời ứng viên. Mỗi ứng viên luôn ở đúng 1 trạng thái.
ATS_STATUSES = [
    ('submitted', 'Đã nộp hồ sơ'),
    ('hr_review', 'Chờ HR xem xét'),
    ('screen_failed', 'Trượt sàng lọc'),
    ('wait_schedule', 'Chờ xếp lịch'),
    ('interview_scheduled', 'Đã hẹn phỏng vấn'),
    ('no_show', 'Vắng phỏng vấn'),
    ('interview_failed', 'Trượt phỏng vấn'),
    ('interview_passed', 'Đậu phỏng vấn'),
    ('wait_onboard', 'Chờ nhận việc'),
    ('declined', 'Từ chối nhận việc'),
    ('on_hold', 'Tạm dừng'),
]

# Đường chuyển hợp lệ. Mọi thay đổi trạng thái (kể cả kéo-thả kanban) đều bị kiểm.
ATS_TRANSITIONS = {
    'submitted': {'hr_review', 'screen_failed', 'wait_schedule', 'on_hold'},
    'hr_review': {'screen_failed', 'wait_schedule', 'on_hold'},
    'screen_failed': {'wait_schedule', 'hr_review'},          # HR lật kết quả (chỉ khi chưa gửi email từ chối)
    'wait_schedule': {'interview_scheduled', 'on_hold'},
    'interview_scheduled': {'no_show', 'interview_failed', 'interview_passed', 'wait_schedule', 'on_hold'},
    'no_show': {'interview_scheduled', 'interview_failed'},
    'interview_failed': set(),
    'interview_passed': {'wait_onboard', 'declined'},
    'wait_onboard': {'declined'},
    'declined': set(),
    'on_hold': {'submitted', 'hr_review', 'wait_schedule'},
}

# Trạng thái kết thúc mà không trúng tuyển → áp thời hạn lưu dữ liệu.
FINAL_NOT_HIRED = ('screen_failed', 'interview_failed', 'declined')
# Đang trong quy trình → khi đóng tin thì chuyển Tạm dừng.
IN_PROCESS = ('submitted', 'hr_review', 'wait_schedule', 'interview_scheduled', 'no_show')


def normalize_phone(phone):
    digits = re.sub(r'\D', '', phone or '')
    if digits.startswith('84') and len(digits) >= 11:
        digits = '0' + digits[2:]
    return digits


class SapionesCandidate(models.Model):
    _inherit = 'sapiones.candidate'

    # ---------- trạng thái ----------
    ats_status = fields.Selection(ATS_STATUSES, string='Trạng thái', default='submitted', required=True,
        tracking=True, index=True, group_expand='_expand_ats_status', copy=False)
    status_date = fields.Datetime(string='Vào trạng thái lúc', readonly=True, copy=False)
    status_log_ids = fields.One2many('sapiones.candidate.status.log', 'candidate_id', string='Lịch sử trạng thái')
    days_in_status = fields.Integer(string='Số ngày ở trạng thái', compute='_compute_days_in_status')

    # ---------- nguồn ----------
    source_channel_id = fields.Many2one('sapiones.apply.channel', string='Kênh ứng tuyển')

    # ---------- sàng lọc ----------
    screening_set_id = fields.Many2one('sapiones.screening.set', string='Bộ câu hỏi đã trả lời', readonly=True)
    answer_ids = fields.One2many('sapiones.screening.answer', 'candidate_id', string='Câu trả lời sàng lọc')
    screening_score = fields.Float(string='Điểm sàng lọc', readonly=True)
    screening_max = fields.Float(string='Điểm tối đa', readonly=True)
    screening_pct = fields.Float(string='% sàng lọc', readonly=True, aggregator='avg')
    screening_result = fields.Selection([
        ('pass', 'Đậu'), ('review', 'Cần HR xem lại'), ('fail', 'Trượt'),
    ], string='Kết quả tự động', readonly=True)
    screening_reason = fields.Char(string='Giải thích kết quả', readonly=True)
    screening_knockout = fields.Boolean(string='Trượt do câu loại', readonly=True)
    reject_reason_id = fields.Many2one('sapiones.reject.reason', string='Lý do loại')
    reject_note = fields.Text(string='Ghi chú loại')

    # ---------- email từ chối gửi trễ ----------
    rejection_due_at = fields.Datetime(string='Hẹn gửi email từ chối', readonly=True, copy=False)
    rejection_sent_at = fields.Datetime(string='Đã gửi email từ chối lúc', readonly=True, copy=False)

    # ---------- đồng ý xử lý dữ liệu ----------
    consent_id = fields.Many2one('sapiones.consent.text', string='Văn bản đã đồng ý', readonly=True, copy=False)
    consent_at = fields.Datetime(string='Đồng ý lúc', readonly=True, copy=False)
    consent_ip = fields.Char(string='IP khi đồng ý', readonly=True, copy=False)
    consent_user_agent = fields.Char(string='Trình duyệt khi đồng ý', readonly=True, copy=False)
    consent_ai = fields.Boolean(string='Đồng ý AI đọc CV', readonly=True, copy=False)
    retention_until = fields.Date(string='Lưu dữ liệu đến', compute='_compute_retention_until', store=True)
    anonymized_at = fields.Datetime(string='Đã ẩn danh lúc', readonly=True, copy=False)

    # ---------- trùng hồ sơ ----------
    phone_normalized = fields.Char(compute='_compute_phone_normalized', store=True, index=True)
    duplicate_of_id = fields.Many2one('sapiones.candidate', string='Có thể trùng với', readonly=True, copy=False)
    is_duplicate = fields.Boolean(string='Nghi trùng', compute='_compute_is_duplicate', store=True)

    mail_count = fields.Integer(string='Email đã gửi', compute='_compute_mail_count')

    # ===================================================================
    @api.model
    def _expand_ats_status(self, states, domain):
        return [k for k, _v in ATS_STATUSES]

    @api.depends('status_date')
    def _compute_days_in_status(self):
        now = fields.Datetime.now()
        for c in self:
            c.days_in_status = (now - c.status_date).days if c.status_date else 0

    @api.depends('phone')
    def _compute_phone_normalized(self):
        for c in self:
            c.phone_normalized = normalize_phone(c.phone) or False

    @api.depends('duplicate_of_id')
    def _compute_is_duplicate(self):
        for c in self:
            c.is_duplicate = bool(c.duplicate_of_id)

    @api.depends('ats_status', 'status_date', 'consent_id.retention_days')
    def _compute_retention_until(self):
        for c in self:
            if c.ats_status in FINAL_NOT_HIRED and c.status_date:
                days = c.consent_id.retention_days or 180
                c.retention_until = (c.status_date + timedelta(days=days)).date()
            else:
                c.retention_until = False

    def _compute_mail_count(self):
        data = self.env['mail.mail'].sudo()._read_group(
            [('model', '=', self._name), ('res_id', 'in', self.ids)], ['res_id'], ['__count'])
        counts = dict(data)
        for c in self:
            c.mail_count = counts.get(c.id, 0)

    # ===================================================================
    # Máy trạng thái
    # ===================================================================
    @api.model_create_multi
    def create(self, vals_list):
        now = fields.Datetime.now()
        for vals in vals_list:
            vals.setdefault('status_date', now)
        recs = super().create(vals_list)
        Log = self.env['sapiones.candidate.status.log'].sudo()
        Log.create([{'candidate_id': r.id, 'from_status': False, 'to_status': r.ats_status} for r in recs])
        recs._check_duplicate()
        return recs

    def write(self, vals):
        if 'ats_status' not in vals:
            return super().write(vals)
        new = vals['ats_status']
        force = self.env.context.get('ats_force')
        changed = self.filtered(lambda c: c.ats_status != new)
        for c in changed:
            if not force and new not in ATS_TRANSITIONS.get(c.ats_status, set()):
                raise UserError(_(
                    'Không chuyển được "%(n)s" từ "%(f)s" sang "%(t)s" — đây không phải bước hợp lệ của quy trình.',
                    n=c.name, f=dict(ATS_STATUSES)[c.ats_status], t=dict(ATS_STATUSES)[new]))
            if c.ats_status == 'screen_failed' and c.rejection_sent_at and not force:
                raise UserError(_('Đã gửi email từ chối cho "%s" nên không lật kết quả được nữa.') % c.name)
        old = {c.id: c.ats_status for c in changed}
        vals = dict(vals, status_date=fields.Datetime.now())
        res = super().write(vals)
        if changed:
            self.env['sapiones.candidate.status.log'].sudo().create([{
                'candidate_id': c.id, 'from_status': old[c.id], 'to_status': new,
                'note': self.env.context.get('ats_note') or False,
            } for c in changed])
            changed._on_status_changed(old)
        return res

    def _on_status_changed(self, old):
        for c in self:
            # Rời trạng thái trượt sàng lọc (HR lật kết quả) → huỷ email từ chối đang hẹn.
            if old.get(c.id) == 'screen_failed' and not c.rejection_sent_at:
                c.rejection_due_at = False
            if c.ats_status == 'screen_failed' and not c.rejection_sent_at:
                sset = c.screening_set_id or self.env['sapiones.screening.set'].sudo()._get_active()
                delay = sset.rejection_delay_hours if sset else 24
                c.rejection_due_at = fields.Datetime.now() + timedelta(hours=delay)
            if c.ats_status == 'on_hold':
                c._send_template('sapiones_ats.mail_template_on_hold')

    def _set_status(self, status, note=None, force=False):
        return self.with_context(ats_force=force, ats_note=note).write({'ats_status': status})

    # ---------- nút thao tác của HR ----------
    def action_screen_pass(self):
        for c in self:
            c._set_status('wait_schedule', note=_('HR cho đậu sàng lọc'))

    def action_send_review(self):
        for c in self:
            c._set_status('hr_review', note=_('Chuyển HR xem lại'))

    def action_open_reject(self):
        return {
            'type': 'ir.actions.act_window', 'name': _('Loại ứng viên'),
            'res_model': 'sapiones.candidate.reject.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_candidate_ids': self.ids},
        }

    def action_hold(self):
        for c in self:
            c._set_status('on_hold', note=_('HR tạm dừng'))

    def action_resume(self):
        for c in self:
            last = c.status_log_ids.filtered(lambda l: l.to_status == 'on_hold')[:1]
            target = last.from_status if last.from_status in ATS_TRANSITIONS['on_hold'] else 'submitted'
            c._set_status(target, note=_('Tiếp tục xử lý'))

    def action_view_mails(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Email đã gửi'), 'res_model': 'mail.mail',
            'view_mode': 'list,form', 'domain': [('model', '=', self._name), ('res_id', '=', self.id)],
        }

    # ===================================================================
    # Nộp hồ sơ + sàng lọc
    # ===================================================================
    @api.model
    def _ats_apply(self, vals, answers, consent=None, channel=None, ip=None, user_agent=None, consent_ai=False):
        """Điểm vào duy nhất khi ứng viên nộp hồ sơ (form công khai, import, script demo).

        vals: giá trị ứng viên (name, phone, email, cv, cv_filename, requisition_id...)
        answers: list dict {question: record, option: record|None, text: str|None}
        """
        consent = consent or self.env['sapiones.consent.text'].sudo()._get_active()
        vals = dict(vals)
        if channel:
            vals.update({'source_channel_id': channel.id, 'source': channel.source or 'website'})
        if consent:
            vals.update({
                'consent_id': consent.id, 'consent_at': fields.Datetime.now(),
                'consent_ip': ip, 'consent_user_agent': (user_agent or '')[:250], 'consent_ai': consent_ai,
            })
        cand = self.create(vals)
        cand._run_screening(answers)
        cand._send_template('sapiones_ats.mail_template_receipt')
        return cand

    def _run_screening(self, answers):
        self.ensure_one()
        sset = (self.requisition_id.screening_set_id
                or self.env['sapiones.screening.set'].sudo()._get_active())
        if not sset:
            return
        ev = sset._evaluate(answers)
        self.env['sapiones.screening.answer'].sudo().create([{
            'candidate_id': self.id,
            'question_id': a['question'].id,
            'option_id': a.get('option') and a['option'].id or False,
            'value_text': a.get('text') or False,
            'score': a.get('option') and a['option'].score or 0.0,
            'knockout': bool(a.get('option') and a['option'].knockout),
        } for a in answers])
        self.write({
            'screening_set_id': sset.id, 'screening_score': ev['score'], 'screening_max': ev['max'],
            'screening_pct': ev['pct'], 'screening_result': ev['result'], 'screening_reason': ev['reason'],
            'screening_knockout': ev['knockout'],
        })
        target = {'pass': 'wait_schedule', 'review': 'hr_review', 'fail': 'screen_failed'}[ev['result']]
        self._set_status(target, note=_('Sàng lọc tự động: %s') % ev['reason'])

    def _check_duplicate(self):
        for c in self:
            if c.duplicate_of_id:
                continue
            dom = [('id', '!=', c.id), ('anonymized_at', '=', False)]
            keys = []
            if c.phone_normalized:
                keys.append(('phone_normalized', '=', c.phone_normalized))
            if c.email:
                keys.append(('email', '=ilike', c.email.strip()))
            if not keys:
                continue
            dom += ['|'] * (len(keys) - 1) + keys
            other = self.with_context(active_test=False).sudo().search(dom, order='id', limit=1)
            if other:
                c.sudo().duplicate_of_id = other.id
                c.sudo().message_post(body=_(
                    'Nghi trùng hồ sơ với <b>%(n)s</b> (#%(i)s) — cùng số điện thoại hoặc email.',
                    n=other.name, i=other.id))
                user = c.requisition_id.requested_by
                if user:
                    c.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                        summary=_('Kiểm tra hồ sơ trùng'),
                        note=_('Ứng viên có thể đã nộp trước đó (#%s).') % other.id)

    # ===================================================================
    # Email
    # ===================================================================
    def _send_template(self, xmlid):
        tmpl = self.env.ref(xmlid, raise_if_not_found=False)
        if not tmpl:
            return
        for c in self.filtered(lambda c: c.email and not c.anonymized_at):
            tmpl.sudo().send_mail(c.id, force_send=False)
            c.sudo().message_post(body=_('Đã xếp gửi email: <b>%s</b> → %s') % (tmpl.name, c.email),
                                  message_type='notification')

    @api.model
    def _cron_send_rejections(self):
        due = self.sudo().search([
            ('ats_status', '=', 'screen_failed'), ('rejection_sent_at', '=', False),
            ('rejection_due_at', '!=', False), ('rejection_due_at', '<=', fields.Datetime.now()),
        ], limit=500)
        for c in due:
            c._send_template('sapiones_ats.mail_template_rejection')
            c.rejection_sent_at = fields.Datetime.now()
        if due:
            _logger.info('ATS: gửi %s email từ chối', len(due))

    # ===================================================================
    # Thời hạn lưu dữ liệu (Luật 91/2025): ẩn danh hồ sơ không trúng tuyển khi hết hạn
    # ===================================================================
    @api.model
    def _cron_retention(self):
        expired = self.with_context(active_test=False).sudo().search([
            ('ats_status', 'in', FINAL_NOT_HIRED), ('anonymized_at', '=', False),
            ('retention_until', '!=', False), ('retention_until', '<', fields.Date.context_today(self)),
        ], limit=500)
        expired._anonymize()
        if expired:
            _logger.info('ATS: ẩn danh %s hồ sơ hết hạn lưu', len(expired))

    def _anonymize(self):
        for c in self:
            c.answer_ids.filtered('value_text').write({'value_text': False})
            c.with_context(ats_force=True).write({
                'name': _('Ứng viên đã ẩn danh #%s') % c.id,
                'email': False, 'phone': False, 'vn_id_card': False,
                'cv': False, 'cv_filename': False, 'note': False,
                'consent_ip': False, 'consent_user_agent': False,
                'expected_salary': 0.0, 'proposed_salary': 0.0,
                'anonymized_at': fields.Datetime.now(), 'active': False,
            })
            c.message_post(body=_('Đã ẩn danh dữ liệu cá nhân do hết thời hạn lưu.'))

    def action_anonymize_now(self):
        """HR xoá dữ liệu theo yêu cầu của chính ứng viên (quyền xoá dữ liệu)."""
        if self.filtered('employee_id'):
            raise UserError(_('Ứng viên đã thành nhân viên — dữ liệu chuyển sang hồ sơ nhân viên, không ẩn danh ở đây.'))
        self._anonymize()


class CandidateStatusLog(models.Model):
    _name = 'sapiones.candidate.status.log'
    _description = 'Lịch sử trạng thái ứng viên'
    _order = 'create_date desc, id desc'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade', index=True)
    from_status = fields.Selection(ATS_STATUSES, string='Từ')
    to_status = fields.Selection(ATS_STATUSES, string='Sang', required=True)
    user_id = fields.Many2one('res.users', string='Người thực hiện', default=lambda self: self.env.user)
    note = fields.Char(string='Ghi chú')
    create_date = fields.Datetime(string='Thời điểm', readonly=True)
