# -*- coding: utf-8 -*-
"""Hẹn giờ phỏng vấn AI sơ bộ + đẩy mục lục lên sàn cho app ứng viên.

- HR bấm "Hẹn phỏng vấn AI" → chọn khung giờ (mặc định 08:00 hôm sau, 24 giờ) → email mời ghi khung giờ + lời dặn.
- Ngoài khung giờ: không bắt đầu, không trả lời được (áp cả web lẫn app). Khung rỗng = như cũ (link 3 ngày).
- Cron nhắc email trước 1 ngày và 1 giờ.
Đặc tả: sapiones/docs/tai_lieu_du_an/ung_vien_tren_app_dac_ta_api.md, mục 2.
"""
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models, _
from odoo.exceptions import UserError

MIN_PER_QUESTION = 2


class AiPrescreenWindow(models.Model):
    _inherit = 'sapiones.ai.prescreen'

    window_start = fields.Datetime(string='Phỏng vấn từ', readonly=True)
    window_end = fields.Datetime(string='Phỏng vấn đến', readonly=True)
    channel = fields.Selection([('web', 'Web'), ('web_voice', 'Web – giọng nói'), ('app', 'App'),
                                ('app_voice', 'App – giọng nói')], string='Kênh', readonly=True)
    prep_note = fields.Text(string='Lời dặn chuẩn bị', readonly=True)
    reschedule_requested_at = fields.Datetime(string='Ứng viên xin hẹn lại lúc', readonly=True)
    reminded_1d = fields.Boolean(readonly=True, copy=False)
    reminded_1h = fields.Boolean(readonly=True, copy=False)
    invite_url = fields.Char(readonly=True, copy=False, groups='base.group_system')

    # ------------------------------------------------------------ khung giờ
    def _window_status(self, now=None):
        """'open' | 'too_early' | 'expired'. Khung rỗng → 'open' (giữ hành vi cũ, hạn theo expires_at)."""
        self.ensure_one()
        now = now or fields.Datetime.now()
        if not self.window_start or not self.window_end:
            return 'open'
        if now < self.window_start:
            return 'too_early'
        if now >= self.window_end:
            return 'expired'
        return 'open'

    def _check_window(self):
        st = self._window_status()
        if st == 'too_early':
            raise UserError(_('Chưa đến giờ phỏng vấn.'))
        if st == 'expired':
            raise UserError(_('Đã quá giờ phỏng vấn.'))

    @api.model
    def _by_token(self, token):
        s = super()._by_token(token)
        if s and s.state in ('sent', 'in_progress') and s.window_end and s.window_end <= fields.Datetime.now():
            s.state = 'expired'
            s._jb_notify()
        return s

    def action_start(self, ip=None, channel='web'):
        self.ensure_one()
        if self.state == 'sent':
            self._check_window()
            res = super().action_start(ip=ip)
            if self.state == 'in_progress':
                self.sudo().channel = channel if channel in ('web', 'app') else 'web'
                self._jb_notify()
            return res
        return super().action_start(ip=ip)

    def _reply(self, text):
        self._check_window()
        mode = self.env.context.get('input_mode')
        if mode == 'voice' and self.channel in ('web', 'app'):
            self.sudo().channel = self.channel + '_voice'
        done = super()._reply(text)
        if done:
            self._jb_notify()
        return done

    def action_cancel(self):
        res = super().action_cancel()
        self._jb_notify()
        return res

    # ------------------------------------------------------------ lời dặn
    def _make_prep_note(self):
        self.ensure_one()
        tmpl = self.candidate_id._interview_template()
        crits = tmpl.criterion_ids.sorted('sequence')
        n = len(crits)
        topics = ', '.join(c.name for c in crits[:6])
        return _('Khoảng %(m)s phút, %(n)s câu hỏi bằng tin nhắn. Chủ đề: %(t)s. '
                 'Nên ở nơi yên tĩnh, mạng ổn định, trả lời bằng lời của bạn, có ví dụ cụ thể càng tốt.') % {
            'm': max(10, n * MIN_PER_QUESTION), 'n': n, 't': topics or _('kinh nghiệm và công việc')}

    # ------------------------------------------------------------ nhắc
    @api.model
    def _cron_remind(self):
        now = fields.Datetime.now()
        tmpl = self.env.ref('sapiones_ats.mail_template_ai_prescreen_reminder', raise_if_not_found=False)
        if not tmpl:
            return
        base = [('state', '=', 'sent'), ('window_start', '>', now)]
        due_1h = self.sudo().search(base + [('reminded_1h', '=', False), ('window_start', '<=', now + timedelta(hours=1))])
        due_1d = self.sudo().search(base + [('reminded_1d', '=', False), ('window_start', '<=', now + timedelta(days=1)),
                                            ('window_start', '>', now + timedelta(hours=1))])
        for s, flag in [(r, 'reminded_1h') for r in due_1h] + [(r, 'reminded_1d') for r in due_1d]:
            if s.candidate_id.email:
                tmpl.sudo().with_context(prescreen_url=s.sudo().invite_url or s._public_url(), when=s._window_text(),
                                         soon=(flag == 'reminded_1h')).send_mail(s.candidate_id.id, force_send=False)
            s.write({flag: True, 'reminded_1d': True} if flag == 'reminded_1h' else {flag: True})

    def _public_url(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        return '%s/phong-van-ai/%s' % (base, self.sudo().token)

    def _window_text(self):
        self.ensure_one()
        if not self.window_start:
            return ''
        tz = pytz.timezone(self.env.user.tz or 'Asia/Ho_Chi_Minh')
        f = lambda d: pytz.utc.localize(d).astimezone(tz).strftime('%H:%M %d/%m/%Y')
        return _('từ %(a)s đến %(b)s') % {'a': f(self.window_start), 'b': f(self.window_end)}

    # ------------------------------------------------------------ đẩy mục lục lên sàn (nếu có connector)
    def _jb_notify(self):
        for s in self:
            s.candidate_id._jb_app_sync()


class CandidatePrescreenSchedule(models.Model):
    _inherit = 'sapiones.candidate'

    prescreen_window_start = fields.Datetime(related='prescreen_id.window_start', string='Hẹn phỏng vấn AI từ')
    prescreen_window_end = fields.Datetime(related='prescreen_id.window_end', string='Hẹn phỏng vấn AI đến')
    prescreen_channel = fields.Selection(related='prescreen_id.channel', string='Kênh phỏng vấn AI')

    def action_send_prescreen(self):
        res = super().action_send_prescreen()
        for c in self:
            c._jb_app_sync()
        return res

    def _jb_app_sync(self):
        """Điểm móc: module sapiones_jobboard_connector ghi đè để đẩy mục lục lên sàn."""
        return False

    def _jb_pv_url(self, prescreen):
        """Điểm móc: link chung tuyendung.sapiones.com/pv/<ticket> (connector ghi đè). False → link cũ."""
        return False

    def action_schedule_prescreen(self):
        cfg = self.env['sapiones.ats.config']._get()
        if not cfg._ai_ready():
            raise UserError(_('Chưa bật AI hoặc chưa kết nối máy chủ AI Sapiones. Xem Tuyển dụng › Cấu hình › '
                              'Cấu hình tuyển dụng.'))
        for c in self:
            if not c._interview_template().criterion_ids:
                raise UserError(_('Chưa có bộ tiêu chí phỏng vấn cho "%s". Tạo ở Tuyển dụng › Cấu hình › Bộ tiêu chí '
                                  'phỏng vấn rồi hẹn lại.') % (c.job_title or c.name))
        confirm = self._ai_charge_check('action_schedule_prescreen')
        if confirm:
            return confirm
        return {
            'type': 'ir.actions.act_window', 'res_model': 'sapiones.ai.prescreen.schedule.wizard',
            'view_mode': 'form', 'target': 'new', 'name': _('Hẹn phỏng vấn AI'),
            'context': {'default_candidate_ids': self.ids},
        }

    def _send_prescreen_scheduled(self, start, end):
        """Như action_send_prescreen nhưng có khung giờ + lời dặn, gửi email mời theo mẫu có giờ hẹn."""
        tmpl = self.env.ref('sapiones_ats.mail_template_ai_prescreen_scheduled')
        for c in self:
            if not c.consent_ai:
                raise UserError(_('%s không đồng ý cho AI đọc CV / phỏng vấn AI. Hãy xét hồ sơ và mời phỏng vấn thường; '
                                  'ứng viên không bị bất lợi vì lựa chọn này.') % c.name)
            if c.ats_status not in ('hr_review', 'wait_schedule', 'interview_scheduled'):
                raise UserError(_('Chỉ hẹn phỏng vấn AI cho ứng viên đã qua sàng lọc và chưa kết luận.'))
            c.prescreen_ids.filtered(lambda s: s.state in ('sent', 'in_progress')).action_cancel()
            s = self.env['sapiones.ai.prescreen'].sudo().create({
                'candidate_id': c.id, 'window_start': start, 'window_end': end, 'expires_at': end,
                # hẹn trong vòng 1 ngày thì email mời đã đủ, không gửi thêm nhắc "1 ngày"
                'reminded_1d': start - fields.Datetime.now() <= timedelta(days=1)})
            s.prep_note = s._make_prep_note()
            c._jb_app_sync()
            url = c._jb_pv_url(s) or s._public_url()
            s.sudo().invite_url = url
            if c.email:
                tmpl.sudo().with_context(prescreen_url=url, when=s._window_text(),
                                         prep_note=s.prep_note).send_mail(c.id, force_send=False)
            c.message_post(body=_('Đã hẹn phỏng vấn sơ bộ với AI %s.') % s._window_text(), message_type='notification')
        return True


class PrescreenScheduleWizard(models.TransientModel):
    _name = 'sapiones.ai.prescreen.schedule.wizard'
    _description = 'Hẹn phỏng vấn AI'

    @api.model
    def _default_start(self):
        tz = pytz.timezone(self.env.user.tz or 'Asia/Ho_Chi_Minh')
        local = datetime.combine(datetime.now(tz).date() + timedelta(days=1), time(8, 0))
        return tz.localize(local).astimezone(pytz.utc).replace(tzinfo=None)

    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    window_start = fields.Datetime(string='Mở từ', required=True, default=_default_start)
    hours = fields.Integer(string='Mở trong (giờ)', required=True, default=24)

    def action_confirm(self):
        self.ensure_one()
        if self.hours < 1 or self.hours > 24 * 7:
            raise UserError(_('Khung giờ từ 1 giờ đến 7 ngày.'))
        if self.window_start + timedelta(hours=self.hours) <= fields.Datetime.now():
            raise UserError(_('Khung giờ đã qua.'))
        self.candidate_ids._send_prescreen_scheduled(self.window_start, self.window_start + timedelta(hours=self.hours))
        return {'type': 'ir.actions.act_window_close'}
