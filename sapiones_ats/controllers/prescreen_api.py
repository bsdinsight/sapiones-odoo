# -*- coding: utf-8 -*-
"""API JSON phỏng vấn AI cho app ứng viên. Token là quyền truy cập (như link email).

Gọi đúng hàm model hiện có (_by_token / action_start / _reply), nên chấm điểm và tính tiền giữ nguyên:
một ứng viên một bản ghi sapiones.ai.prescreen dù làm trên web hay app.
Hợp đồng: sapiones/docs/tai_lieu_du_an/ung_vien_tren_app_dac_ta_api.md, mục 5.3.
"""
import json
import threading
import time
from collections import defaultdict, deque

from odoo import http, _
from odoo.exceptions import UserError
from odoo.http import request

from ..models.ai_prescreen import MAX_ANSWER

# Giới hạn tốc độ theo (token, IP) và theo IP, trong bộ nhớ từng tiến trình.
_RL_LOCK = threading.Lock()
_RL = defaultdict(deque)
LIMITS = {'read': (60, 60), 'write': (12, 60), 'ip': (240, 60)}   # (số lần, trong N giây)


def _limited(key, kind):
    n, sec = LIMITS[kind]
    now = time.monotonic()
    with _RL_LOCK:
        q = _RL[(kind, key)]
        while q and now - q[0] > sec:
            q.popleft()
        if len(q) >= n:
            return True
        q.append(now)
        if len(_RL) > 50000:   # dọn khi phình
            for k in [k for k, v in _RL.items() if not v or now - v[-1] > 600]:
                _RL.pop(k, None)
    return False


def _json(data, status=200):
    return request.make_json_response(data, status=status)


def _err(code, message, status=400, **extra):
    e = {'code': code, 'message': message}
    e.update(extra)
    return _json({'error': e}, status=status)


def _iso(d):
    return (d.isoformat() + 'Z') if d else None


class AtsPrescreenApi(http.Controller):

    def _guard(self, token, kind):
        ip = request.httprequest.remote_addr or ''
        if _limited(ip, 'ip') or _limited('%s|%s' % (token[:64], ip), kind):
            return None, _err('rate_limited', _('Bạn thao tác quá nhanh. Thử lại sau ít giây.'), 429)
        s = request.env['sapiones.ai.prescreen'].sudo()._by_token(token) if token and len(token) <= 128 else None
        if not s:
            # 404 chung, không lộ công ty hay buổi phỏng vấn có tồn tại hay không
            return None, _err('not_found', _('Không tìm thấy.'), 404)
        return s, None

    def _msgs(self, s):
        return [{'id': m.id, 'role': m.role, 'kind': m.kind or '', 'content': m.content, 'at': _iso(m.create_date)}
                for m in s.message_ids.sorted('id')]

    def _state_err(self, s):
        st = s._window_status()
        if s.state == 'done':
            return _err('done', _('Bạn đã hoàn thành buổi phỏng vấn này.'), 409)
        if s.state in ('expired', 'cancelled') or st == 'expired':
            return _err('expired', _('Buổi phỏng vấn đã hết hạn.'), 410)
        if st == 'too_early':
            return _err('too_early', _('Chưa đến giờ phỏng vấn.'), 409, window_start=_iso(s.window_start))
        return None

    def _body(self):
        try:
            return json.loads(request.httprequest.get_data(as_text=True) or '{}')
        except Exception:
            return {}

    @http.route('/api/ai-interview/<string:token>', type='http', auth='public', methods=['GET'], csrf=False,
                sitemap=False)
    def info(self, token, **kw):
        s, e = self._guard(token, 'read')
        if e:
            return e
        cand = s.candidate_id
        tmpl = cand._interview_template()
        return _json({
            'company': cand.company_id.name, 'job_title': cand.job_title or '', 'state': s.state,
            'window_start': _iso(s.window_start), 'window_end': _iso(s.window_end),
            'prep_note': s.prep_note or '', 'question_count': len(tmpl.criterion_ids),
            'consent_text': _('Tôi đồng ý để AI ghi nhận và tóm tắt câu trả lời của tôi cho mục đích tuyển dụng. '
                              'Dữ liệu do %s xử lý; AI không quyết định kết quả tuyển dụng.') % cand.company_id.name,
            'can_start': s.state == 'sent' and s._window_status() == 'open',
        })

    @http.route('/api/ai-interview/<string:token>/start', type='http', auth='public', methods=['POST'], csrf=False,
                sitemap=False)
    def start(self, token, **kw):
        s, e = self._guard(token, 'write')
        if e:
            return e
        if s.state == 'in_progress':      # vào lại trong khung giờ: tiếp câu đang dở
            e = self._state_err(s)
            return e or _json({'state': s.state, 'messages': self._msgs(s)})
        e = self._state_err(s)
        if e:
            return e
        d = self._body()
        if d.get('consent') is not True:
            return _err('consent_required', _('Bạn cần đồng ý trước khi bắt đầu.'), 400)
        try:
            s.action_start(ip=request.httprequest.remote_addr, channel='app' if d.get('channel') == 'app' else 'web')
        except UserError as ex:
            return _err('cannot_start', str(ex), 409)
        return _json({'state': s.state, 'messages': self._msgs(s)})

    @http.route('/api/ai-interview/<string:token>/messages', type='http', auth='public', methods=['GET'],
                csrf=False, sitemap=False)
    def messages(self, token, **kw):
        s, e = self._guard(token, 'read')
        if e:
            return e
        return _json({'state': s.state, 'messages': self._msgs(s), 'done': s.state == 'done'})

    @http.route('/api/ai-interview/<string:token>/reply', type='http', auth='public', methods=['POST'], csrf=False,
                sitemap=False)
    def reply(self, token, **kw):
        s, e = self._guard(token, 'write')
        if e:
            return e
        e = self._state_err(s)
        if e:
            return e
        if s.state != 'in_progress':
            return _err('not_started', _('Buổi phỏng vấn chưa bắt đầu.'), 409)
        d = self._body()
        text = (d.get('text') or '')
        mode = d.get('input_mode') if d.get('input_mode') in ('text', 'voice') else 'text'
        if not isinstance(text, str) or not text.strip():
            return _err('empty', _('Bạn chưa nhập câu trả lời.'), 400)
        if len(text) > MAX_ANSWER:
            return _err('too_long', _('Câu trả lời tối đa %s ký tự.') % MAX_ANSWER, 400)
        last = s.message_ids.sorted('id')[-1:].id or 0
        try:
            done = s.with_context(input_mode=mode)._reply(text)
        except UserError as ex:
            return _err('cannot_reply', str(ex), 409)
        new = [m for m in self._msgs(s) if m['id'] > last]
        return _json({'messages': new, 'done': bool(done)})


class AtsCandidateAppApi(http.Controller):
    """Ứng viên (qua app, bằng candidate_token sàn cấp) xin hẹn lại phỏng vấn AI và phản hồi lời mời trực tiếp."""

    def _guard(self, token):
        ip = request.httprequest.remote_addr or ''
        if _limited(ip, 'ip') or _limited('c|%s|%s' % (token[:64], ip), 'write'):
            return None, _err('rate_limited', _('Bạn thao tác quá nhanh. Thử lại sau ít giây.'), 429)
        c = request.env['sapiones.candidate'].sudo()._by_app_token(token)
        if not c:
            return None, _err('not_found', _('Không tìm thấy.'), 404)
        return c, None

    def _body(self):
        try:
            return json.loads(request.httprequest.get_data(as_text=True) or '{}')
        except Exception:
            return {}

    @http.route('/api/ung-vien/<string:token>/schedule', type='http', auth='public', methods=['GET'],
                csrf=False, sitemap=False)
    def schedule(self, token, **kw):
        """Chỉ lịch hẹn của chính ứng viên: khung phỏng vấn AI, yêu cầu hẹn lại, lời mời trực tiếp. Không gì khác."""
        c, e = self._guard(token)
        if e:
            return e
        ps = c.prescreen_id.sudo()
        inv = c._current_invite()
        return _json({
            'ai': {'state': ps.state, 'window_start': _iso(ps.window_start), 'window_end': _iso(ps.window_end),
                   'reschedule': ps._reschedule_dict()} if ps and ps.state != 'cancelled' else None,
            'invite': inv._invite_dict() if inv else None,
        })

    @http.route('/api/ung-vien/<string:token>/ai-reschedule', type='http', auth='public', methods=['POST'],
                csrf=False, sitemap=False)
    def ai_reschedule(self, token, **kw):
        c, e = self._guard(token)
        if e:
            return e
        ps = c.prescreen_id
        if not ps or ps.state not in ('sent', 'expired'):
            return _err('not_allowed', _('Không có buổi phỏng vấn AI để hẹn lại.'), 409)
        if ps.reschedule_state == 'pending':
            return _err('pending', _('Bạn đã gửi yêu cầu, đang chờ công ty duyệt.'), 409)
        d = self._body()
        try:
            ps._request_reschedule(d.get('slots'), d.get('note'))
        except UserError as ex:
            return _err('invalid_slots', str(ex), 400)
        return _json({'reschedule': ps._reschedule_dict()})

    def _invite(self, c, iid):
        inv = request.env['sapiones.interview'].sudo().browse(int(iid)).exists()
        return inv if inv and inv.candidate_id == c else None

    @http.route('/api/ung-vien/<string:token>/interviews/<int:iid>/confirm', type='http', auth='public',
                methods=['POST'], csrf=False, sitemap=False)
    def interview_confirm(self, token, iid, **kw):
        c, e = self._guard(token)
        if e:
            return e
        inv = self._invite(c, iid)
        if not inv:
            return _err('not_found', _('Không tìm thấy.'), 404)
        try:
            inv._cand_confirm()
        except UserError as ex:
            return _err('not_allowed', str(ex), 409)
        return _json({'invite': inv._invite_dict()})

    @http.route('/api/ung-vien/<string:token>/interviews/<int:iid>/change', type='http', auth='public',
                methods=['POST'], csrf=False, sitemap=False)
    def interview_change(self, token, iid, **kw):
        c, e = self._guard(token)
        if e:
            return e
        inv = self._invite(c, iid)
        if not inv:
            return _err('not_found', _('Không tìm thấy.'), 404)
        d = self._body()
        if not d.get('slots') and not (d.get('note') or '').strip():
            return _err('empty', _('Hãy chọn khung giờ khác hoặc ghi lý do.'), 400)
        try:
            inv._cand_change(d.get('slots'), d.get('note'))
        except UserError as ex:
            return _err('invalid_slots', str(ex), 400)
        return _json({'invite': inv._invite_dict()})
