# -*- coding: utf-8 -*-
"""Trang phỏng vấn sơ bộ với AI cho ứng viên (không cần tài khoản — mã trên link là khoá truy cập)."""
from odoo import http, _
from odoo.exceptions import UserError
from odoo.http import request


class AtsPrescreenController(http.Controller):

    def _msgs(self, s):
        return [{'id': m.id, 'role': m.role, 'content': m.content} for m in s.message_ids.sorted('id')]

    @http.route('/phong-van-ai/<string:token>', type='http', auth='public', methods=['GET'], sitemap=False)
    def page(self, token, **kw):
        s = request.env['sapiones.ai.prescreen'].sudo()._by_token(token)
        cand = s.candidate_id
        return request.render('sapiones_ats.prescreen_page', {
            's': s, 'cand': cand, 'token': token, 'title': _('Phỏng vấn sơ bộ'),
            'company': cand.company_id if cand else request.env.company,
            'n_questions': len(cand._interview_template().criterion_ids) if cand else 0,
            'window': s._window_status() if s else 'open',
            'when': s._window_text() if s else '',
        })

    @http.route('/phong-van-ai/<string:token>/bat-dau', type='http', auth='public', methods=['POST'], sitemap=False)
    def start(self, token, consent=None, **kw):
        s = request.env['sapiones.ai.prescreen'].sudo()._by_token(token)
        if s and s.state == 'sent' and consent and s._window_status() == 'open':
            try:
                s.action_start(ip=request.httprequest.remote_addr, channel='web')
            except UserError:
                pass
        return request.redirect('/phong-van-ai/%s' % token)

    @http.route('/phong-van-ai/<string:token>/tin-nhan', type='jsonrpc', auth='public', methods=['POST'], sitemap=False)
    def messages(self, token, **kw):
        s = request.env['sapiones.ai.prescreen'].sudo()._by_token(token)
        if not s:
            return {'error': _('Link không hợp lệ.')}
        return {'state': s.state, 'messages': self._msgs(s)}

    @http.route('/phong-van-ai/<string:token>/tra-loi', type='jsonrpc', auth='public', methods=['POST'], sitemap=False)
    def reply(self, token, text=None, input_mode=None, **kw):
        s = request.env['sapiones.ai.prescreen'].sudo()._by_token(token)
        if not s or s.state != 'in_progress' or s._window_status() != 'open':
            return {'error': _('Buổi phỏng vấn không còn mở.'), 'state': s.state if s else 'invalid'}
        try:
            s.with_context(input_mode='voice' if input_mode == 'voice' else 'text')._reply(text)
        except UserError as e:
            return {'error': str(e), 'state': s.state, 'messages': self._msgs(s)}
        return {'state': s.state, 'messages': self._msgs(s)}
