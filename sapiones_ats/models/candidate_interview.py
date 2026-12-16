# -*- coding: utf-8 -*-
"""Đợt B nối vào ứng viên: câu hỏi phỏng vấn (AI/mặc định), xếp lịch, cảnh báo chờ lâu."""
import base64
import logging
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .ai_client import AiError, call_ai, cv_parts, parse_json
from .interview import _plain

_logger = logging.getLogger(__name__)
MAX_AI_ATTEMPTS = 3


class SapionesCandidate(models.Model):
    _inherit = 'sapiones.candidate'

    interview_ids = fields.One2many('sapiones.interview', 'candidate_id', string='Buổi phỏng vấn')
    interview_count = fields.Integer(compute='_compute_interview_count')
    next_interview_start = fields.Datetime(string='Lịch phỏng vấn', compute='_compute_interview_info', store=True)
    next_interview_id = fields.Many2one('sapiones.interview', compute='_compute_interview_info', store=True)

    question_ids = fields.One2many('sapiones.interview.question', 'candidate_id', string='Câu hỏi phỏng vấn')
    ai_q_state = fields.Selection([
        ('none', 'Chưa chuẩn bị'),
        ('pending', 'Đang chờ AI'),
        ('done', 'AI đã gợi ý'),
        ('fallback', 'Dùng câu hỏi mặc định'),
    ], string='Chuẩn bị câu hỏi', default='none', readonly=True, copy=False)
    ai_q_attempts = fields.Integer(readonly=True, copy=False)
    ai_q_note = fields.Char(string='Ghi chú chuẩn bị câu hỏi', readonly=True, copy=False)

    def _compute_interview_count(self):
        for c in self:
            c.interview_count = len(c.interview_ids)

    @api.depends('interview_ids.state', 'interview_ids.start')
    def _compute_interview_info(self):
        for c in self:
            nxt = c.interview_ids.filtered(lambda i: i.state == 'scheduled').sorted('start')[:1]
            c.next_interview_id = nxt.id or False
            c.next_interview_start = nxt.start or False

    # ---------------------------------------------------------------- email (gộp email của buổi PV)
    def _compute_mail_count(self):
        super()._compute_mail_count()
        Mail = self.env['mail.mail'].sudo()
        for c in self:
            if c.interview_ids:
                c.mail_count += Mail.search_count([('model', '=', 'sapiones.interview'),
                                                   ('res_id', 'in', c.interview_ids.ids)])

    def action_view_mails(self):
        res = super().action_view_mails()
        res['domain'] = ['|', '&', ('model', '=', self._name), ('res_id', '=', self.id),
                         '&', ('model', '=', 'sapiones.interview'), ('res_id', 'in', self.interview_ids.ids)]
        return res

    # ---------------------------------------------------------------- trạng thái
    def _on_status_changed(self, old):
        super()._on_status_changed(old)
        for c in self:
            # Đậu sàng lọc → bắt đầu chuẩn bị câu hỏi phỏng vấn ngay (FR3.3), chạy nền.
            if c.ats_status == 'wait_schedule' and c.ai_q_state == 'none' and not c.question_ids:
                c.ai_q_state = 'pending'
            # Rời quy trình phỏng vấn (tạm dừng...) → huỷ lịch đang hẹn.
            if old.get(c.id) == 'interview_scheduled' and c.ats_status == 'on_hold':
                c.interview_ids.filtered(lambda i: i.state == 'scheduled').action_cancel(notify=False)

    # ---------------------------------------------------------------- câu hỏi phỏng vấn
    def _interview_template(self):
        self.ensure_one()
        return self.requisition_id.interview_template_id \
            or self.env['sapiones.interview.template'].search([], limit=1)

    def _set_default_questions(self, note):
        self.ensure_one()
        tmpl = self._interview_template()
        vals = []
        for c in tmpl.criterion_ids:
            for q in c._default_question_list():
                vals.append({'candidate_id': self.id, 'criterion_id': c.id, 'name': q,
                             'source': 'default', 'sequence': c.sequence})
        self.question_ids.filtered(lambda q: q.source != 'manual').unlink()
        self.env['sapiones.interview.question'].create(vals)
        self.write({'ai_q_state': 'fallback', 'ai_q_note': note})

    def _generate_questions(self):
        """Sinh câu hỏi theo CV. Mọi lỗi đều rơi về bộ câu hỏi mặc định (FR5.3, FR5.10)."""
        self.ensure_one()
        cfg = self.env['sapiones.ats.config']._get(self.company_id)
        if not cfg._ai_ready():
            return self._set_default_questions(_('Chưa bật AI — dùng câu hỏi mặc định.'))
        if not self.consent_ai:
            return self._set_default_questions(_('Ứng viên không đồng ý cho AI đọc CV — dùng câu hỏi mặc định.'))
        tmpl = self._interview_template()
        if not tmpl.criterion_ids:
            return self._set_default_questions(_('Chưa có bộ tiêu chí phỏng vấn.'))
        text, attachment = cv_parts(base64.b64decode(self.cv) if self.cv else b'', self.cv_filename)
        if not text.strip() and not attachment:
            return self._set_default_questions(_('Không đọc được CV — dùng câu hỏi mặc định.'))

        prohibited = cfg._prohibited()
        crit_lines = '\n'.join('- %s: %s' % (c.name, c.description or '') for c in tmpl.criterion_ids)
        system = (
            'Bạn là trợ lý tuyển dụng, viết tiếng Việt tự nhiên, lịch sự. Bạn soạn câu hỏi phỏng vấn dựa trên CV '
            'và tiêu chí đánh giá. TUYỆT ĐỐI không hỏi và không dựa vào các chủ đề: %s. '
            'Không nhắc tới thông tin nhạy cảm có trong CV. Chỉ trả về đúng một object JSON.' % ', '.join(prohibited))
        prompt = (
            'Vị trí: %(job)s\nMô tả công việc: %(jd)s\n\nTiêu chí đánh giá:\n%(crit)s\n\n'
            'Hãy soạn %(n)s câu hỏi phỏng vấn, phân bổ đều cho các tiêu chí, ưu tiên câu hỏi dựa vào kinh nghiệm '
            'cụ thể trong CV. Với mỗi câu ghi căn cứ ngắn từ CV.\n'
            'Trả về JSON: {"cv_readable": true, "questions": [{"criterion": "<tên tiêu chí y nguyên>", '
            '"question": "...", "rationale": "..."}]}. Nếu CV không đọc được hoặc quá ít thông tin, trả '
            '{"cv_readable": false, "questions": []}.\n\nCV:\n%(cv)s'
        ) % {'job': self.job_title or '', 'jd': _plain(self.requisition_id.job_description)[:1500] or '(không có)',
             'crit': crit_lines, 'n': cfg.ai_question_count or 6,
             'cv': text.strip() or '(CV đính kèm dạng tệp)'}
        data = parse_json(call_ai(self.env, self, 'gen_questions', system, prompt, attachment=attachment))
        if not data.get('cv_readable', True) or not data.get('questions'):
            return self._set_default_questions(_('AI báo CV không đủ thông tin — dùng câu hỏi mặc định.'))

        by_name = {c.name.strip().lower(): c for c in tmpl.criterion_ids}
        vals, dropped = [], 0
        for q in data['questions']:
            text_q = (q.get('question') or '').strip()
            if not text_q:
                continue
            if any(t in text_q.lower() for t in prohibited):
                dropped += 1
                continue
            crit = by_name.get((q.get('criterion') or '').strip().lower()) or tmpl.criterion_ids[:1]
            vals.append({'candidate_id': self.id, 'criterion_id': crit.id, 'name': text_q,
                         'rationale': (q.get('rationale') or '')[:500], 'source': 'ai',
                         'sequence': crit.sequence})
        if not vals:
            return self._set_default_questions(_('AI không tạo được câu hỏi hợp lệ — dùng câu hỏi mặc định.'))
        self.question_ids.filtered(lambda q: q.source != 'manual').unlink()
        self.env['sapiones.interview.question'].create(vals)
        note = _('AI gợi ý %s câu hỏi từ CV.') % len(vals)
        if dropped:
            note += _(' Đã loại %s câu chạm chủ đề cấm.') % dropped
        self.write({'ai_q_state': 'done', 'ai_q_note': note})

    def action_generate_questions(self):
        """Nút "Sinh lại câu hỏi" (FR5.2) — chạy ngay; lỗi AI thì dùng bộ mặc định."""
        for c in self:
            try:
                c._generate_questions()
            except AiError as e:
                c._set_default_questions(_('AI lỗi (%s) — dùng câu hỏi mặc định.') % str(e)[:120])
        return True

    @api.model
    def _cron_ai_questions(self):
        """Hàng đợi nền: chuẩn bị câu hỏi cho ứng viên vừa đậu sàng lọc, thử lại tối đa 3 lần."""
        todo = self.sudo().search([('ai_q_state', '=', 'pending')], limit=20, order='id')
        for c in todo:
            try:
                c._generate_questions()
            except AiError as e:
                c.ai_q_attempts += 1
                _logger.info('ATS AI câu hỏi lỗi (#%s, lần %s): %s', c.id, c.ai_q_attempts, e)
                if c.ai_q_attempts >= MAX_AI_ATTEMPTS:
                    c._set_default_questions(_('AI lỗi sau %s lần thử — dùng câu hỏi mặc định.') % MAX_AI_ATTEMPTS)
                    c.message_post(body=_('Không chuẩn bị được câu hỏi bằng AI: %s') % e)
            self.env.cr.commit()        # mỗi ứng viên một giao dịch: lỗi người sau không mất kết quả người trước

    # ---------------------------------------------------------------- xếp lịch
    def action_schedule(self):
        self.ensure_one()
        resched = self.env['sapiones.interview'].browse(self.env.context.get('reschedule_interview_id') or [])
        if not resched and self.ats_status not in ('wait_schedule', 'no_show'):
            raise UserError(_('Chỉ xếp lịch cho ứng viên "Chờ xếp lịch" hoặc "Vắng phỏng vấn".'))
        interviewer = resched.interviewer_id or self._default_interviewer()
        wiz = self.env['sapiones.interview.schedule.wizard'].create({
            'candidate_id': self.id, 'interviewer_id': interviewer.id,
            'reschedule_id': resched.id or False,
        })
        wiz._load_slots()
        return {
            'type': 'ir.actions.act_window', 'name': _('Đổi lịch phỏng vấn') if resched else _('Xếp lịch phỏng vấn'),
            'res_model': wiz._name, 'res_id': wiz.id, 'view_mode': 'form', 'target': 'new',
        }

    def action_open_interview_page(self):
        self.ensure_one()
        iv = self.next_interview_id or self.interview_ids[:1]
        if not iv:
            raise UserError(_('Ứng viên chưa có lịch phỏng vấn.'))
        return iv.action_open_page()

    # ---------------------------------------------------------------- cảnh báo (FR4.7)
    @api.model
    def _cron_alerts(self):
        cfg = self.env['sapiones.ats.config']._get()
        Act = self.env['mail.activity'].sudo()
        todo_type = self.env.ref('mail.mail_activity_data_todo')

        def _alert(record, user, summary, note):
            if not user or Act.search_count([('res_model', '=', record._name), ('res_id', '=', record.id),
                                             ('summary', '=', summary), ('user_id', '=', user.id)]):
                return
            record.sudo().activity_schedule(activity_type_id=todo_type.id, user_id=user.id,
                                            summary=summary, note=note)

        # Ứng viên chờ xếp lịch quá lâu
        limit = fields.Datetime.now() - timedelta(days=cfg.wait_alert_days or 3)
        for c in self.sudo().search([('ats_status', '=', 'wait_schedule'), ('status_date', '<', limit)]):
            _alert(c, c.requisition_id.requested_by, _('Ứng viên chờ xếp lịch quá hạn'),
                   _('Đã chờ %s ngày chưa có lịch phỏng vấn.') % c.days_in_status)

        # Người phỏng vấn chưa khai lịch rảnh cho những ngày tới
        today = fields.Date.context_today(self)
        horizon = today + timedelta(days=cfg.availability_alert_days or 7)
        Req = self.env['sapiones.recruitment.requisition'].sudo()
        for req in Req.search([('state', '=', 'approved'),
                               '|', ('interviewer_ids', '!=', False), ('store_ids.manager_ids', '!=', False)]):
            for user in req.interviewer_ids | req.store_ids.manager_ids:
                if not user._ats_free_slots(today, horizon):
                    _alert(req, req.requested_by or user, _('Người phỏng vấn chưa khai lịch rảnh'),
                           _('%s chưa có khung giờ trống nào trong %s ngày tới — ứng viên không xếp lịch được.')
                           % (user.name, cfg.availability_alert_days or 7))


class SapionesRequisition(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    interviewer_ids = fields.Many2many('res.users', 'sapiones_requisition_interviewer_rel', 'requisition_id',
                                       'user_id', string='Người phỏng vấn',
                                       help='Người phỏng vấn (vd. cửa hàng trưởng) — lịch rảnh của họ dùng để xếp lịch.')
    interview_template_id = fields.Many2one('sapiones.interview.template', string='Bộ tiêu chí phỏng vấn',
                                            help='Để trống = dùng bộ tiêu chí đầu tiên.')
