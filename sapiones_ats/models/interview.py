# -*- coding: utf-8 -*-
"""Buổi phỏng vấn (BRD FR4–FR5): lịch, chấm điểm theo tiêu chí có trọng số, AI nhận xét, quyết định."""
import logging
import re
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .ai_client import AiError, call_ai, parse_json

_logger = logging.getLogger(__name__)

RATINGS = [('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')]


def _plain(html):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html or '')).strip()


class SapionesInterview(models.Model):
    _name = 'sapiones.interview'
    _description = 'Buổi phỏng vấn'
    _order = 'start desc, id desc'
    _inherit = ['mail.thread']

    name = fields.Char(compute='_compute_name', store=True)
    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade',
                                   index=True)
    requisition_id = fields.Many2one(related='candidate_id.requisition_id', store=True, string='Yêu cầu tuyển dụng')
    job_title = fields.Char(related='candidate_id.job_title', string='Vị trí')
    interviewer_id = fields.Many2one('res.users', string='Người phỏng vấn', required=True, tracking=True, index=True)
    start = fields.Datetime(string='Bắt đầu', required=True, tracking=True)
    stop = fields.Datetime(string='Kết thúc', required=True)
    start_display = fields.Char(string='Thời gian', compute='_compute_start_display')
    location = fields.Char(string='Địa điểm')
    state = fields.Selection([
        ('scheduled', 'Đã hẹn'),
        ('done', 'Đã phỏng vấn'),
        ('no_show', 'Vắng mặt'),
        ('cancelled', 'Đã huỷ'),
    ], string='Trạng thái', default='scheduled', required=True, tracking=True, index=True)
    reminder_sent_at = fields.Datetime(string='Đã nhắc lúc', readonly=True, copy=False)

    template_id = fields.Many2one('sapiones.interview.template', string='Bộ tiêu chí', readonly=True)
    score_ids = fields.One2many('sapiones.interview.score', 'interview_id', string='Chấm điểm')
    question_ids = fields.One2many(related='candidate_id.question_ids', string='Câu hỏi', readonly=False)
    notes = fields.Text(string='Ghi chú chung')
    overall_rating = fields.Float(string='Điểm tổng (/5)', compute='_compute_overall', store=True,
                                  aggregator='avg', digits=(16, 2))
    overall_pct = fields.Float(string='Điểm tổng (%)', compute='_compute_overall', store=True, aggregator='avg')
    rated_all = fields.Boolean(compute='_compute_overall', store=True)

    # ---------- AI nhận xét (chỉ tham khảo) ----------
    ai_state = fields.Selection([('none', 'Chưa chạy'), ('done', 'Đã có'), ('error', 'Lỗi')],
                                default='none', string='AI nhận xét', readonly=True)
    ai_summary = fields.Text(string='AI tóm tắt', readonly=True)
    ai_strengths = fields.Text(string='Điểm mạnh (AI)', readonly=True)
    ai_weaknesses = fields.Text(string='Điểm cần lưu ý (AI)', readonly=True)
    ai_flags = fields.Text(string='Điểm thiếu nhất quán (AI)', readonly=True)
    ai_recommendation = fields.Selection([('pass', 'Nên nhận'), ('consider', 'Cân nhắc'), ('fail', 'Không nên nhận')],
                                         string='AI đề xuất', readonly=True)
    ai_error = fields.Char(string='Lỗi AI', readonly=True)
    ai_reviewed_at = fields.Datetime(readonly=True)

    # ---------- quyết định ----------
    decision = fields.Selection([('pass', 'Đậu'), ('fail', 'Trượt')], string='Kết luận', readonly=True,
                                tracking=True, copy=False)
    fail_reason_id = fields.Many2one('sapiones.reject.reason', string='Lý do trượt', readonly=True)
    decision_note = fields.Text(string='Ghi chú kết luận', readonly=True)
    decided_by = fields.Many2one('res.users', string='Người kết luận', readonly=True)
    decided_at = fields.Datetime(string='Kết luận lúc', readonly=True)
    ai_matches_decision = fields.Selection([('yes', 'Khớp'), ('no', 'Không khớp'), ('na', 'Không so được')],
        string='AI khớp quyết định', compute='_compute_ai_match', store=True,
        help='So đề xuất AI với quyết định cuối: "Nên nhận" ↔ Đậu, "Không nên nhận" ↔ Trượt. '
             '"Cân nhắc" hoặc chưa chạy AI → không so được. Dùng cho báo cáo tỷ lệ khớp.')

    @api.depends('candidate_id.name', 'start')
    def _compute_name(self):
        for i in self:
            i.name = _('PV %s') % (i.candidate_id.name or '')

    @api.depends('start', 'interviewer_id')
    def _compute_start_display(self):
        for i in self:
            user = i.interviewer_id or self.env.user
            i.start_display = user._ats_fmt(i.start, '%H:%M, %A %d/%m/%Y').replace(
                'Monday', 'Thứ Hai').replace('Tuesday', 'Thứ Ba').replace('Wednesday', 'Thứ Tư').replace(
                'Thursday', 'Thứ Năm').replace('Friday', 'Thứ Sáu').replace('Saturday', 'Thứ Bảy').replace(
                'Sunday', 'Chủ Nhật') if i.start else ''

    @api.depends('score_ids.rating', 'score_ids.weight')
    def _compute_overall(self):
        for i in self:
            rated = i.score_ids.filtered('rating')
            w = sum(rated.mapped('weight'))
            i.overall_rating = sum(int(s.rating) * s.weight for s in rated) / w if w else 0.0
            i.overall_pct = i.overall_rating / 5.0 * 100.0
            i.rated_all = bool(i.score_ids) and len(rated) == len(i.score_ids)

    @api.depends('decision', 'ai_recommendation')
    def _compute_ai_match(self):
        for i in self:
            if not i.decision or i.ai_recommendation not in ('pass', 'fail'):
                i.ai_matches_decision = 'na'
            else:
                i.ai_matches_decision = 'yes' if i.ai_recommendation == i.decision else 'no'

    # ------------------------------------------------------------------ tạo
    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        for i in recs:
            tmpl = i.candidate_id.requisition_id.interview_template_id \
                or self.env['sapiones.interview.template'].search([], limit=1)
            if tmpl:
                i.template_id = tmpl.id
                self.env['sapiones.interview.score'].create([{
                    'interview_id': i.id, 'criterion_id': c.id, 'sequence': c.sequence,
                } for c in tmpl.criterion_ids])
        return recs

    def _send(self, xmlid):
        tmpl = self.env.ref(xmlid, raise_if_not_found=False)
        for i in self.filtered(lambda i: i.candidate_id.email and not i.candidate_id.anonymized_at):
            if tmpl:
                tmpl.sudo().send_mail(i.id, force_send=False)
                i.candidate_id.sudo().message_post(
                    body=_('Đã xếp gửi email: <b>%s</b> → %s') % (tmpl.name, i.candidate_id.email),
                    message_type='notification')

    # ------------------------------------------------------------------ thao tác
    def action_open_page(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': '/phong-van/%s' % self.id, 'target': 'self'}

    def action_open_decide(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Kết luận phỏng vấn'),
            'res_model': 'sapiones.interview.decide.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_interview_id': self.id},
        }

    def action_mark_no_show(self):
        for i in self:
            if i.state != 'scheduled':
                raise UserError(_('Chỉ đánh dấu vắng cho buổi đang hẹn.'))
            i.state = 'no_show'
            i.candidate_id._set_status('no_show', note=_('Vắng buổi phỏng vấn %s') % i.start_display)

    def action_cancel(self, notify=True):
        for i in self:
            if i.state != 'scheduled':
                continue
            i.state = 'cancelled'
            cand = i.candidate_id
            if cand.ats_status == 'interview_scheduled' and not cand.interview_ids.filtered(
                    lambda x: x.state == 'scheduled'):
                cand._set_status('wait_schedule', note=_('Huỷ lịch phỏng vấn'))
            if notify:
                i._send('sapiones_ats.mail_template_interview_cancel')

    def action_reschedule(self):
        self.ensure_one()
        return self.candidate_id.with_context(reschedule_interview_id=self.id).action_schedule()

    def _check_can_decide(self, decision):
        self.ensure_one()
        user = self.env.user
        if user != self.interviewer_id and user not in self.candidate_id.store_id.manager_ids \
                and not user.has_group('hr.group_hr_manager'):
            raise UserError(_('Chỉ người phỏng vấn hoặc quản lý nhân sự mới được kết luận.'))
        if self.decision:
            raise UserError(_('Buổi phỏng vấn này đã có kết luận.'))
        allowed = ('scheduled', 'no_show') if decision == 'fail' else ('scheduled',)
        if self.state not in allowed:
            raise UserError(_('Buổi phỏng vấn ở trạng thái "%s" không kết luận được.') %
                            dict(self._fields['state'].selection)[self.state])
        if decision == 'pass' and not self.rated_all:
            raise UserError(_('Cần chấm đủ tất cả tiêu chí trước khi kết luận Đậu.'))

    def action_decide(self, decision, reason_id=None, note=None):
        """Kết luận của người phỏng vấn (FR5.8). Trượt bắt buộc có lý do."""
        self.ensure_one()
        self._check_can_decide(decision)
        if decision == 'fail' and not reason_id:
            raise UserError(_('Phải chọn lý do khi kết luận Trượt.'))
        self.write({
            'decision': decision, 'fail_reason_id': reason_id or False, 'decision_note': note or False,
            'decided_by': self.env.user.id, 'decided_at': fields.Datetime.now(),
            'state': 'done' if self.state == 'scheduled' else self.state,
        })
        cand = self.candidate_id
        if decision == 'pass':
            cand._set_status('interview_passed', note=_('Đậu phỏng vấn — điểm %.2f/5') % self.overall_rating)
        else:
            reason = self.env['sapiones.reject.reason'].browse(reason_id)
            cand.write({'reject_reason_id': reason.id, 'reject_note': note or False})
            cand._set_status('interview_failed', note=_('Trượt phỏng vấn: %s') % reason.name)
            cand._send_template('sapiones_ats.mail_template_interview_fail')
        return True

    # ------------------------------------------------------------------ AI nhận xét (FR5.7)
    def action_ai_review(self):
        """Không bao giờ ném lỗi ra ngoài: AI lỗi chỉ ghi lại, phỏng vấn vẫn hoàn tất được (FR5.10)."""
        self.ensure_one()
        cfg = self.env['sapiones.ats.config']._get(self.candidate_id.company_id)
        if not cfg._ai_ready():
            self.write({'ai_state': 'error', 'ai_error': _('Chưa bật / chưa cấu hình AI.')})
            return False
        if not self.candidate_id.consent_ai:   # cùng điều kiện với đọc CV, sinh câu hỏi, phỏng vấn AI
            self.write({'ai_state': 'error', 'ai_error': _('Ứng viên chưa đồng ý cho AI xử lý dữ liệu, '
                                                           'nên AI không nhận xét buổi phỏng vấn này.')})
            return False
        lines = []
        for s in self.score_ids:
            c = s.criterion_id
            desc = s.rating and getattr(c, 'desc_%s' % s.rating) or ''
            lines.append('- %s (trọng số %s%%): %s/5%s%s' % (
                c.name, int(c.weight), s.rating or 'chưa chấm', desc and ' — "%s"' % desc or '',
                s.note and '. Ghi chú: %s' % s.note or ''))
        qa = ['- [%s] %s → %s' % (q.criterion_id.name or '', q.name, q.answer_note)
              for q in self.question_ids if not q.skipped and q.answer_note]
        prohibited = ', '.join(cfg._prohibited())
        system = (
            'Bạn là trợ lý tuyển dụng, viết tiếng Việt, ngắn gọn, khách quan. Bạn CHỈ đưa ra nhận xét tham khảo; '
            'người phỏng vấn mới là người quyết định. Không đánh giá dựa trên các chủ đề nhạy cảm: %s. '
            'Chỉ trả về đúng một object JSON, không thêm chữ nào khác.' % prohibited)
        prompt = (
            'Vị trí: %(job)s\n\nĐiểm theo tiêu chí (thang 1–5):\n%(lines)s\n\nĐiểm tổng theo trọng số: %(ov).2f/5\n\n'
            'Câu hỏi và ghi chú câu trả lời:\n%(qa)s\n\nGhi chú chung của người phỏng vấn:\n%(notes)s\n\n'
            'Trả về JSON dạng {"summary": "2-3 câu", "strengths": ["..."], "weaknesses": ["..."], '
            '"recommendation": "pass|consider|fail", "inconsistencies": ["chỗ điểm số và ghi chú mâu thuẫn nhau, '
            'hoặc tiêu chí điểm cao/thấp mà không có căn cứ trong ghi chú"]}'
        ) % {'job': self.job_title or '', 'lines': '\n'.join(lines), 'ov': self.overall_rating,
             'qa': '\n'.join(qa) or '(không có)', 'notes': self.notes or '(không có)'}
        try:
            data = parse_json(call_ai(self.env, self.candidate_id, 'review', system, prompt))
        except AiError as e:
            _logger.info('ATS AI review lỗi (PV #%s): %s', self.id, e)
            self.write({'ai_state': 'error', 'ai_error': str(e)[:250]})
            return False
        rec = data.get('recommendation')
        self.write({
            'ai_state': 'done', 'ai_error': False, 'ai_reviewed_at': fields.Datetime.now(),
            'ai_summary': data.get('summary') or '',
            'ai_strengths': '\n'.join('• %s' % x for x in data.get('strengths') or []),
            'ai_weaknesses': '\n'.join('• %s' % x for x in data.get('weaknesses') or []),
            'ai_flags': '\n'.join('• %s' % x for x in data.get('inconsistencies') or []),
            'ai_recommendation': rec if rec in ('pass', 'consider', 'fail') else 'consider',
        })
        return True

    # ------------------------------------------------------------------ cron
    @api.model
    def _cron_reminders(self):
        cfg_hours = self.env['sapiones.ats.config']._get().reminder_hours or 24
        now = fields.Datetime.now()
        due = self.sudo().search([
            ('state', '=', 'scheduled'), ('reminder_sent_at', '=', False),
            ('start', '>', now), ('start', '<=', now + timedelta(hours=cfg_hours)),
        ], limit=500)
        for i in due:
            i._send('sapiones_ats.mail_template_interview_reminder')
            i.reminder_sent_at = now
        if due:
            _logger.info('ATS: gửi %s email nhắc phỏng vấn', len(due))


class InterviewScore(models.Model):
    _name = 'sapiones.interview.score'
    _description = 'Điểm theo tiêu chí phỏng vấn'
    _order = 'sequence, id'

    interview_id = fields.Many2one('sapiones.interview', required=True, ondelete='cascade', index=True)
    criterion_id = fields.Many2one('sapiones.interview.criterion', string='Tiêu chí', required=True, ondelete='restrict')
    sequence = fields.Integer(default=10)
    weight = fields.Float(related='criterion_id.weight', store=True, string='Trọng số (%)')
    rating = fields.Selection(RATINGS, string='Điểm (1–5)')
    rating_desc = fields.Char(string='Diễn giải', compute='_compute_rating_desc')
    note = fields.Text(string='Ghi chú')

    @api.depends('rating', 'criterion_id')
    def _compute_rating_desc(self):
        for s in self:
            s.rating_desc = s.rating and getattr(s.criterion_id, 'desc_%s' % s.rating) or ''


class InterviewQuestion(models.Model):
    """Bộ câu hỏi chuẩn bị cho từng ứng viên (AI sinh từ CV / mặc định / người phỏng vấn tự thêm)."""
    _name = 'sapiones.interview.question'
    _description = 'Câu hỏi phỏng vấn'
    _order = 'sequence, id'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade', index=True)
    criterion_id = fields.Many2one('sapiones.interview.criterion', string='Tiêu chí', ondelete='set null')
    sequence = fields.Integer(default=10)
    name = fields.Text(string='Câu hỏi', required=True)
    rationale = fields.Text(string='Căn cứ từ CV')
    source = fields.Selection([('ai', 'AI gợi ý'), ('default', 'Mặc định'), ('manual', 'Tự thêm')],
                              string='Nguồn', default='manual', required=True)
    skipped = fields.Boolean(string='Bỏ qua')
    answer_note = fields.Text(string='Ghi chú câu trả lời')
