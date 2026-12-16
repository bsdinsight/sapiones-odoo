# -*- coding: utf-8 -*-
"""Lịch rảnh của người phỏng vấn (BRD FR4.1): khai theo tuần + ngoại lệ theo ngày → cắt thành khung giờ."""
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

WEEKDAYS = [('0', 'Thứ Hai'), ('1', 'Thứ Ba'), ('2', 'Thứ Tư'), ('3', 'Thứ Năm'),
            ('4', 'Thứ Sáu'), ('5', 'Thứ Bảy'), ('6', 'Chủ Nhật')]


def _hours_to_time(h):
    h = max(0.0, min(h, 23.999))
    return time(int(h), int(round((h % 1) * 60)) % 60)


class InterviewerAvailability(models.Model):
    _name = 'sapiones.interviewer.availability'
    _description = 'Lịch rảnh hằng tuần của người phỏng vấn'
    _order = 'user_id, weekday, hour_from'

    user_id = fields.Many2one('res.users', string='Người phỏng vấn', required=True, index=True,
                              default=lambda self: self.env.user, ondelete='cascade')
    weekday = fields.Selection(WEEKDAYS, string='Thứ', required=True, default='0')
    hour_from = fields.Float(string='Từ giờ', required=True, default=9.0)
    hour_to = fields.Float(string='Đến giờ', required=True, default=11.0)

    @api.constrains('hour_from', 'hour_to')
    def _check_hours(self):
        for a in self:
            if not 0 <= a.hour_from < a.hour_to <= 24:
                raise ValidationError(_('Giờ bắt đầu phải nhỏ hơn giờ kết thúc (0–24).'))


class InterviewerAvailabilityException(models.Model):
    _name = 'sapiones.interviewer.availability.exception'
    _description = 'Ngoại lệ lịch rảnh theo ngày'
    _order = 'date desc, hour_from'

    user_id = fields.Many2one('res.users', string='Người phỏng vấn', required=True, index=True,
                              default=lambda self: self.env.user, ondelete='cascade')
    date = fields.Date(string='Ngày', required=True)
    kind = fields.Selection([
        ('off', 'Bận / nghỉ'),
        ('extra', 'Rảnh thêm'),
    ], string='Loại', required=True, default='off')
    all_day = fields.Boolean(string='Cả ngày', default=True)
    hour_from = fields.Float(string='Từ giờ', default=9.0)
    hour_to = fields.Float(string='Đến giờ', default=17.0)
    note = fields.Char(string='Ghi chú')

    @api.constrains('hour_from', 'hour_to', 'all_day', 'kind')
    def _check_hours(self):
        for e in self:
            if (e.kind == 'extra' or not e.all_day) and not 0 <= e.hour_from < e.hour_to <= 24:
                raise ValidationError(_('Giờ bắt đầu phải nhỏ hơn giờ kết thúc (0–24).'))


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _ats_tz(self):
        self.ensure_one()
        return pytz.timezone(self.tz or self.env.company.partner_id.tz or 'Asia/Ho_Chi_Minh')

    def _ats_free_slots(self, date_from, date_to, exclude_interview=None):
        """Khung giờ trống của người phỏng vấn trong [date_from, date_to] (date, theo giờ địa phương).

        Trả về list (start_utc, stop_utc) dạng datetime naive UTC — đúng kiểu Odoo lưu.
        """
        self.ensure_one()
        cfg = self.env['sapiones.ats.config']._get()
        step = timedelta(minutes=max(cfg.slot_minutes or 30, 5))
        tz = self._ats_tz()
        Avail = self.env['sapiones.interviewer.availability'].sudo()
        Exc = self.env['sapiones.interviewer.availability.exception'].sudo()
        rules = Avail.search([('user_id', '=', self.id)])
        excs = Exc.search([('user_id', '=', self.id), ('date', '>=', date_from), ('date', '<=', date_to)])
        dom = [('interviewer_id', '=', self.id), ('state', '=', 'scheduled'),
               ('start', '<', datetime.combine(date_to + timedelta(days=1), time.min)),
               ('stop', '>', datetime.combine(date_from - timedelta(days=1), time.min))]
        if exclude_interview:
            dom.append(('id', '!=', exclude_interview.id))
        busy = [(i.start, i.stop) for i in self.env['sapiones.interview'].sudo().search(dom)]
        earliest = fields.Datetime.now() + timedelta(hours=cfg.min_notice_hours or 0)

        slots = []
        day = date_from
        while day <= date_to:
            day_exc = excs.filtered(lambda e: e.date == day)
            windows = [(r.hour_from, r.hour_to) for r in rules if int(r.weekday) == day.weekday()]
            windows += [(e.hour_from, e.hour_to) for e in day_exc if e.kind == 'extra']
            offs = [(0.0, 24.0) if e.all_day else (e.hour_from, e.hour_to)
                    for e in day_exc if e.kind == 'off']
            for h_from, h_to in sorted(windows):
                cur = tz.localize(datetime.combine(day, _hours_to_time(h_from)))
                end = tz.localize(datetime.combine(day, _hours_to_time(h_to)))
                while cur + step <= end:
                    nxt = cur + step
                    lf = cur.hour + cur.minute / 60.0
                    lt = lf + step.total_seconds() / 3600.0
                    if not any(lf < o_to and lt > o_from for o_from, o_to in offs):
                        s = cur.astimezone(pytz.utc).replace(tzinfo=None)
                        e = nxt.astimezone(pytz.utc).replace(tzinfo=None)
                        if s >= earliest and not any(s < b_to and e > b_from for b_from, b_to in busy):
                            slots.append((s, e))
                    cur = nxt
            day += timedelta(days=1)
        return sorted(set(slots))

    def _ats_fmt(self, dt_utc, fmt='%H:%M %d/%m/%Y'):
        """Định dạng giờ UTC theo múi giờ của người phỏng vấn (dùng trong email, màn hình)."""
        self.ensure_one()
        if not dt_utc:
            return ''
        return pytz.utc.localize(dt_utc).astimezone(self._ats_tz()).strftime(fmt)
