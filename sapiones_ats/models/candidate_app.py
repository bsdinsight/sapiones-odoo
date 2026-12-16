# -*- coding: utf-8 -*-
"""Ứng viên thao tác từ app (qua sàn): xin hẹn lại phỏng vấn AI, phản hồi lời mời phỏng vấn trực tiếp,
trả lời bằng giọng nói (lưu chế độ nhập).

- Mỗi ứng viên có `app_token` riêng (chỉ quản trị hệ thống đọc) để app gọi /api/ung-vien/<token>/...
- Xin hẹn lại: ứng viên gửi tối đa 3 khung → HR bấm "Duyệt khung này" (một chạm) → hẹn lại + email + đẩy lên app.
- Lời mời trực tiếp: ứng viên xác nhận hoặc xin đổi giờ (kèm khung đề xuất) → HR thấy trên lịch và hồ sơ.
Đặc tả: sapiones/docs/tai_lieu_du_an/ung_vien_tren_app_dac_ta_api_bo_sung.md, mục D, E, F, G.
"""
import json
import secrets
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

MAX_SLOTS = 3
SLOT_MIN_H, SLOT_MAX_H, SLOT_DAYS = 1, 24, 14


def _iso(d):
    return (d.isoformat() + 'Z') if d else None


def parse_slots(slots, now=None):
    """[{start, end}] ISO UTC → [(start, end)] đã kiểm; lỗi → UserError."""
    now = now or fields.Datetime.now()
    if not isinstance(slots, list) or not 1 <= len(slots) <= MAX_SLOTS:
        raise UserError(_('Chọn từ 1 đến %s khung giờ.') % MAX_SLOTS)
    out = []
    for sl in slots:
        try:
            a = fields.Datetime.to_datetime(str(sl.get('start')).replace('T', ' ').replace('Z', '')[:19])
            b = fields.Datetime.to_datetime(str(sl.get('end')).replace('T', ' ').replace('Z', '')[:19])
        except Exception:
            raise UserError(_('Khung giờ không hợp lệ.'))
        if not a or not b or b <= a:
            raise UserError(_('Khung giờ không hợp lệ.'))
        h = (b - a).total_seconds() / 3600
        if h < SLOT_MIN_H or h > SLOT_MAX_H:
            raise UserError(_('Mỗi khung dài từ %s đến %s giờ.') % (SLOT_MIN_H, SLOT_MAX_H))
        if a < now - timedelta(minutes=5) or a > now + timedelta(days=SLOT_DAYS):
            raise UserError(_('Khung giờ phải trong %s ngày tới.') % SLOT_DAYS)
        out.append((a, b))
    return out


class PrescreenMessageMode(models.Model):
    _inherit = 'sapiones.ai.prescreen.message'

    input_mode = fields.Selection([('text', 'Gõ chữ'), ('voice', 'Giọng nói')], string='Cách trả lời')

    @api.model_create_multi
    def create(self, vals_list):
        mode = self.env.context.get('input_mode')
        if mode in ('text', 'voice'):
            for v in vals_list:
                if v.get('role') == 'candidate' and not v.get('input_mode'):
                    v['input_mode'] = mode
        return super().create(vals_list)


class PrescreenReschedule(models.Model):
    _inherit = 'sapiones.ai.prescreen'

    reschedule_state = fields.Selection([('pending', 'Chờ HR duyệt'), ('approved', 'Đã duyệt'),
                                         ('declined', 'Đã từ chối')], string='Xin hẹn lại', readonly=True, copy=False)
    reschedule_note = fields.Text(string='Ứng viên ghi chú', readonly=True)
    reschedule_decline_reason = fields.Char(string='Lý do từ chối hẹn lại', readonly=True)
    slot_ids = fields.One2many('sapiones.ai.prescreen.slot', 'prescreen_id', string='Khung ứng viên đề xuất',
                               readonly=True)

    def _request_reschedule(self, slots, note):
        self.ensure_one()
        if self.state not in ('sent', 'expired'):
            raise UserError(_('Buổi phỏng vấn này không xin hẹn lại được.'))
        if self.reschedule_state == 'pending':
            raise UserError('pending')
        parsed = parse_slots(slots)
        self.sudo().slot_ids.unlink()
        self.sudo().write({
            'reschedule_state': 'pending', 'reschedule_note': (note or '')[:500],
            'reschedule_requested_at': fields.Datetime.now(), 'reschedule_decline_reason': False,
            'slot_ids': [(0, 0, {'start': a, 'end': b}) for a, b in parsed]})
        cand = self.candidate_id
        cand.message_post(body=_('Ứng viên xin hẹn lại phỏng vấn AI (%s khung). Duyệt trên tab Phỏng vấn AI.')
                          % len(parsed), message_type='notification')
        cand.sudo().activity_schedule('mail.mail_activity_data_todo', summary=_('Duyệt xin hẹn lại phỏng vấn AI'),
                                      user_id=(self.create_uid or cand.requisition_id.requested_by or self.env.user).id)
        cand._jb_app_sync()
        return True

    def _reschedule_dict(self):
        self.ensure_one()
        if not self.reschedule_state:
            return None
        return {'state': self.reschedule_state, 'note': self.reschedule_note or '',
                'decline_reason': self.reschedule_decline_reason or '',
                'slots': [{'start': _iso(s.start), 'end': _iso(s.end), 'chosen': s.state == 'approved'}
                          for s in self.slot_ids.sorted('start')]}

    def action_decline_reschedule(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'sapiones.ai.prescreen.decline.wizard',
                'view_mode': 'form', 'target': 'new', 'name': _('Từ chối hẹn lại'),
                'context': {'default_prescreen_id': self.id}}


class PrescreenSlot(models.Model):
    _name = 'sapiones.ai.prescreen.slot'
    _description = 'Khung giờ ứng viên đề xuất (xin hẹn lại phỏng vấn AI)'
    _order = 'start'

    prescreen_id = fields.Many2one('sapiones.ai.prescreen', required=True, ondelete='cascade', index=True)
    start = fields.Datetime(string='Từ', required=True)
    end = fields.Datetime(string='Đến', required=True)
    state = fields.Selection([('proposed', 'Đề xuất'), ('approved', 'Đã chọn'), ('declined', 'Không chọn')],
                             default='proposed', required=True)

    def action_approve(self):
        """Một chạm: hẹn lại đúng khung này, email mời, đẩy lên app."""
        self.ensure_one()
        ps = self.prescreen_id
        if ps.reschedule_state != 'pending':
            raise UserError(_('Yêu cầu này đã được xử lý.'))
        end = self.end
        if end <= fields.Datetime.now():
            raise UserError(_('Khung này đã qua. Chọn khung khác hoặc tự hẹn giờ mới.'))
        ps.sudo().write({'reschedule_state': 'approved'})
        ps.slot_ids.write({'state': 'declined'})
        self.state = 'approved'
        cand = ps.candidate_id
        cand.activity_ids.filtered(lambda a: a.summary == _('Duyệt xin hẹn lại phỏng vấn AI')).action_done()
        cand._send_prescreen_scheduled(max(self.start, fields.Datetime.now()), end)
        # khung mới đã tạo bản ghi phỏng vấn mới; giữ trạng thái "đã duyệt" trên bản ghi mới để app hiện
        new = cand.prescreen_id
        if new and new != ps:
            new.sudo().write({'reschedule_state': 'approved', 'slot_ids': [(0, 0, {
                'start': s.start, 'end': s.end, 'state': s.state}) for s in ps.slot_ids]})
            cand._jb_app_sync()
        return True


class PrescreenDeclineWizard(models.TransientModel):
    _name = 'sapiones.ai.prescreen.decline.wizard'
    _description = 'Từ chối xin hẹn lại phỏng vấn AI'

    prescreen_id = fields.Many2one('sapiones.ai.prescreen', required=True)
    reason = fields.Char(string='Lý do (ứng viên sẽ thấy)', required=True)

    def action_confirm(self):
        ps = self.prescreen_id
        ps.sudo().write({'reschedule_state': 'declined', 'reschedule_decline_reason': self.reason})
        ps.slot_ids.write({'state': 'declined'})
        ps.candidate_id.activity_ids.filtered(
            lambda a: a.summary == _('Duyệt xin hẹn lại phỏng vấn AI')).action_done()
        ps.candidate_id._jb_app_sync()
        return {'type': 'ir.actions.act_window_close'}


class InterviewResponse(models.Model):
    _inherit = 'sapiones.interview'

    map_url = fields.Char(string='Link bản đồ', help='Dán link Google Maps; để trống thì app tự mở bản đồ theo địa chỉ.')
    cand_response = fields.Selection([('none', 'Chưa phản hồi'), ('confirmed', 'Đã xác nhận'),
                                      ('change_requested', 'Xin đổi giờ')], string='Ứng viên phản hồi',
                                     default='none', readonly=True, copy=False, tracking=True)
    cand_response_at = fields.Datetime(string='Phản hồi lúc', readonly=True, copy=False)
    cand_response_note = fields.Text(string='Ứng viên ghi chú', readonly=True, copy=False)
    cand_proposed_slots = fields.Text(string='Khung ứng viên đề xuất', readonly=True, copy=False)
    cand_proposed_text = fields.Char(string='Ứng viên đề xuất', compute='_compute_cand_proposed_text')

    @api.depends('cand_proposed_slots')
    def _compute_cand_proposed_text(self):
        for i in self:
            try:
                slots = json.loads(i.cand_proposed_slots or '[]')
            except ValueError:
                slots = []
            parts = []
            for sl in slots:
                a = fields.Datetime.to_datetime(sl['start'].replace('T', ' ').replace('Z', ''))
                b = fields.Datetime.to_datetime(sl['end'].replace('T', ' ').replace('Z', ''))
                parts.append('%s – %s' % (fields.Datetime.context_timestamp(i, a).strftime('%H:%M %d/%m'),
                                          fields.Datetime.context_timestamp(i, b).strftime('%H:%M %d/%m')))
            i.cand_proposed_text = '; '.join(parts) or False

    def _cand_confirm(self):
        self.ensure_one()
        if self.state != 'scheduled':
            raise UserError(_('Lịch này không còn hiệu lực.'))
        self.sudo().write({'cand_response': 'confirmed', 'cand_response_at': fields.Datetime.now(),
                           'cand_response_note': False, 'cand_proposed_slots': False})
        self.candidate_id.message_post(body=_('Ứng viên đã xác nhận lịch phỏng vấn %s.') % (self.start_display or ''),
                                       message_type='notification')
        self.candidate_id._jb_app_sync()

    def _cand_change(self, slots, note):
        self.ensure_one()
        if self.state != 'scheduled':
            raise UserError(_('Lịch này không còn hiệu lực.'))
        parsed = parse_slots(slots) if slots else []
        self.sudo().write({
            'cand_response': 'change_requested', 'cand_response_at': fields.Datetime.now(),
            'cand_response_note': (note or '')[:500],
            'cand_proposed_slots': json.dumps([{'start': _iso(a), 'end': _iso(b)} for a, b in parsed])})
        self.candidate_id.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=self.interviewer_id.id,
                                      summary=_('Ứng viên xin đổi giờ phỏng vấn'),
                                      note=(note or '') + ('<br/>' + self.cand_proposed_text if parsed else ''))
        self.candidate_id.message_post(body=_('Ứng viên xin đổi giờ phỏng vấn. %s') % (self.cand_proposed_text or ''),
                                       message_type='notification')
        self.candidate_id._jb_app_sync()

    def _invite_dict(self):
        self.ensure_one()
        return {'id': self.id, 'start': _iso(self.start), 'stop': _iso(self.stop), 'location': self.location or '',
                'map_url': self.map_url or '', 'response': self.cand_response or 'none',
                'interviewer_title': self.interviewer_id.employee_id.job_title or '' if self.interviewer_id else ''}

    def write(self, vals):
        moved = {'start', 'stop', 'location'} & set(vals)
        if moved and 'cand_response' not in vals:
            vals = dict(vals, cand_response='none', cand_proposed_slots=False)   # đổi lịch → xin xác nhận lại
        res = super().write(vals)
        if moved or 'state' in vals or 'map_url' in vals:
            self.mapped('candidate_id')._jb_app_sync()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        recs.mapped('candidate_id')._jb_app_sync()
        return recs


class CandidateAppToken(models.Model):
    _inherit = 'sapiones.candidate'

    app_token = fields.Char(copy=False, index=True, groups='base.group_system')
    prescreen_reschedule_state = fields.Selection(related='prescreen_id.reschedule_state',
                                                  string='Xin hẹn lại phỏng vấn AI')
    prescreen_reschedule_note = fields.Text(related='prescreen_id.reschedule_note', string='Ứng viên ghi chú')
    prescreen_slot_ids = fields.One2many(related='prescreen_id.slot_ids', string='Khung ứng viên đề xuất')

    def action_decline_reschedule(self):
        self.ensure_one()
        return self.prescreen_id.action_decline_reschedule()

    def _app_token(self):
        self.ensure_one()
        c = self.sudo()
        if not c.app_token:
            c.app_token = secrets.token_urlsafe(24)
        return c.app_token

    def _revoke_app_token(self):
        self.sudo().write({'app_token': False})
        return None

    @api.model
    def _by_app_token(self, token):
        if not token or len(token) > 64:
            return self.browse()
        return self.sudo().search([('app_token', '=', token)], limit=1)

    def _current_invite(self):
        self.ensure_one()
        return self.env['sapiones.interview'].sudo().search(
            [('candidate_id', '=', self.id), ('state', '=', 'scheduled')], order='start desc', limit=1)
