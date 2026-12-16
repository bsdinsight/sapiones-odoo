# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError


def _book(env, candidate, interviewer, start, stop, location=None, reschedule=None):
    """Đặt một buổi phỏng vấn + chuyển trạng thái + gửi thư mời. Dùng chung cho xếp lẻ và xếp nhóm."""
    busy = env['sapiones.interview'].sudo().search_count([
        ('interviewer_id', '=', interviewer.id), ('state', '=', 'scheduled'),
        ('start', '<', stop), ('stop', '>', start),
    ] + ([('id', '!=', reschedule.id)] if reschedule else []))
    if busy:
        raise UserError(env._('Khung giờ này vừa có lịch khác. Vui lòng tải lại và chọn khung khác.'))
    if reschedule:
        reschedule.action_cancel(notify=False)
    iv = env['sapiones.interview'].create({
        'candidate_id': candidate.id, 'interviewer_id': interviewer.id, 'start': start, 'stop': stop,
        'location': location or candidate.requisition_id.work_location or False,
    })
    if candidate.ats_status != 'interview_scheduled':
        candidate._set_status('interview_scheduled', note=env._('Hẹn phỏng vấn %s', iv.start_display))
    iv._send('sapiones_ats.mail_template_interview_reschedule' if reschedule
             else 'sapiones_ats.mail_template_interview_invite')
    return iv


class InterviewScheduleWizard(models.TransientModel):
    _name = 'sapiones.interview.schedule.wizard'
    _description = 'Xếp lịch phỏng vấn'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, readonly=True)
    reschedule_id = fields.Many2one('sapiones.interview', string='Đổi lịch cho buổi', readonly=True)
    interviewer_id = fields.Many2one('res.users', string='Người phỏng vấn', required=True)
    date_from = fields.Date(string='Từ ngày', required=True, default=fields.Date.context_today)
    days = fields.Integer(string='Số ngày', default=lambda self: self.env['sapiones.ats.config']._get().horizon_days)
    location = fields.Char(string='Địa điểm')
    slot_ids = fields.One2many('sapiones.interview.schedule.slot', 'wizard_id', string='Khung giờ trống')
    slot_count = fields.Integer(compute='_compute_slot_count')

    @api.depends('slot_ids')
    def _compute_slot_count(self):
        for w in self:
            w.slot_count = len(w.slot_ids)

    def _load_slots(self):
        for w in self:
            w.slot_ids.unlink()
            if not w.location:
                w.location = w.candidate_id.requisition_id.work_location
            slots = w.interviewer_id._ats_free_slots(
                w.date_from, w.date_from + timedelta(days=max(w.days, 1) - 1), exclude_interview=w.reschedule_id)
            self.env['sapiones.interview.schedule.slot'].create([
                {'wizard_id': w.id, 'start': s, 'stop': e} for s, e in slots[:200]])

    def action_reload(self):
        self._load_slots()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Xếp lịch phỏng vấn')}


class InterviewScheduleSlot(models.TransientModel):
    _name = 'sapiones.interview.schedule.slot'
    _description = 'Khung giờ trống'
    _order = 'start'

    wizard_id = fields.Many2one('sapiones.interview.schedule.wizard', required=True, ondelete='cascade')
    start = fields.Datetime(required=True)
    stop = fields.Datetime(required=True)
    label = fields.Char(string='Khung giờ', compute='_compute_label')

    @api.depends('start', 'stop')
    def _compute_label(self):
        for s in self:
            u = s.wizard_id.interviewer_id
            s.label = '%s – %s' % (u._ats_fmt(s.start, '%a %d/%m  %H:%M'), u._ats_fmt(s.stop, '%H:%M'))
            for en, vi in (('Mon', 'T2'), ('Tue', 'T3'), ('Wed', 'T4'), ('Thu', 'T5'), ('Fri', 'T6'),
                           ('Sat', 'T7'), ('Sun', 'CN')):
                s.label = s.label.replace(en, vi)

    def action_book(self):
        self.ensure_one()
        w = self.wizard_id
        _book(self.env, w.candidate_id, w.interviewer_id, self.start, self.stop, w.location, w.reschedule_id)
        return {'type': 'ir.actions.act_window_close'}


class InterviewGroupWizard(models.TransientModel):
    """Xếp lịch theo nhóm (FR4.3–4.5): đề xuất → người dùng chỉnh → xác nhận gửi thư mời hàng loạt.

    Thuật toán: khung trống của người phỏng vấn trong ngày (đã trừ lịch đã chốt — không bao giờ dời lịch
    đã chốt) xếp theo giờ; ứng viên chờ xếp lịch xếp theo thời điểm nộp (nộp trước ưu tiên trước).
    Gán lần lượt → số người được xếp là tối đa (= min(số khung, số ứng viên)) và các khung liền nhau.
    """
    _name = 'sapiones.interview.group.wizard'
    _description = 'Xếp lịch phỏng vấn theo nhóm'

    interviewer_id = fields.Many2one('res.users', string='Người phỏng vấn', required=True,
                                     default=lambda self: self.env.user)
    date = fields.Date(string='Ngày phỏng vấn', required=True,
                       default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    requisition_ids = fields.Many2many('sapiones.recruitment.requisition', 'sapiones_iv_group_wiz_req_rel',
                                       'wizard_id', 'requisition_id', string='Chỉ các yêu cầu tuyển dụng',
                                       domain=[('state', '=', 'approved')],
                                       help='Để trống = mọi yêu cầu có gán người phỏng vấn này.')
    line_ids = fields.One2many('sapiones.interview.group.line', 'wizard_id', string='Đề xuất xếp lịch')
    unassigned_ids = fields.One2many('sapiones.interview.group.unassigned', 'wizard_id', string='Chưa xếp được')
    proposed = fields.Boolean()

    def action_propose(self):
        self.ensure_one()
        self.line_ids.unlink()
        self.unassigned_ids.unlink()
        Cand = self.env['sapiones.candidate']
        dom = [('ats_status', '=', 'wait_schedule'),
               '|', ('store_id.manager_ids', 'in', self.interviewer_id.id),
               '&', ('store_id.manager_ids', '=', False), ('requisition_id.interviewer_ids', 'in', self.interviewer_id.id)]
        if self.requisition_ids:
            dom.append(('requisition_id', 'in', self.requisition_ids.ids))
        cands = Cand.search(dom, order='create_date, id')
        slots = self.interviewer_id._ats_free_slots(self.date, self.date)
        lines, missing = [], []
        for c in cands:
            if len(lines) < len(slots):
                s, e = slots[len(lines)]
                lines.append({'wizard_id': self.id, 'candidate_id': c.id, 'start': s, 'stop': e})
            else:
                missing.append((c, _('Hết khung giờ trống trong ngày')))
        if not slots and cands:
            missing = [(c, _('Người phỏng vấn chưa khai lịch rảnh ngày này')) for c in cands]
            lines = []
        self.env['sapiones.interview.group.line'].create(lines)
        self.env['sapiones.interview.group.unassigned'].create(
            [{'wizard_id': self.id, 'candidate_id': c.id, 'reason': r} for c, r in missing])
        self.proposed = True
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': _('Xếp lịch theo nhóm')}

    def action_confirm(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_('Không có ứng viên nào trong đề xuất.'))
        for l in self.line_ids.sorted('start'):
            _book(self.env, l.candidate_id, self.interviewer_id, l.start, l.stop)
        return {'type': 'ir.actions.act_window_close'}


class InterviewGroupLine(models.TransientModel):
    _name = 'sapiones.interview.group.line'
    _description = 'Đề xuất xếp lịch'
    _order = 'start'

    wizard_id = fields.Many2one('sapiones.interview.group.wizard', required=True, ondelete='cascade')
    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True)
    job_title = fields.Char(related='candidate_id.job_title')
    applied_at = fields.Datetime(related='candidate_id.create_date', string='Nộp lúc')
    start = fields.Datetime(string='Bắt đầu', required=True)
    stop = fields.Datetime(string='Kết thúc', required=True)


class InterviewGroupUnassigned(models.TransientModel):
    _name = 'sapiones.interview.group.unassigned'
    _description = 'Ứng viên chưa xếp được lịch'

    wizard_id = fields.Many2one('sapiones.interview.group.wizard', required=True, ondelete='cascade')
    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên')
    job_title = fields.Char(related='candidate_id.job_title')
    reason = fields.Char(string='Lý do')


class InterviewDecideWizard(models.TransientModel):
    _name = 'sapiones.interview.decide.wizard'
    _description = 'Kết luận phỏng vấn'

    interview_id = fields.Many2one('sapiones.interview', required=True, readonly=True)
    decision = fields.Selection([('pass', 'Đậu'), ('fail', 'Trượt')], required=True, default='pass')
    reason_id = fields.Many2one('sapiones.reject.reason', string='Lý do trượt',
                                domain=[('stage', 'in', ('interview', 'any'))])
    note = fields.Text(string='Ghi chú')

    def action_confirm(self):
        self.interview_id.action_decide(self.decision, self.reason_id.id, self.note)
        return {'type': 'ir.actions.act_window_close'}
