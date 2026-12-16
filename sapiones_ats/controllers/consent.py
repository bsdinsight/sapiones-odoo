# -*- coding: utf-8 -*-
"""Trang xin đồng ý cho hồ sơ nhập từ nguồn ngoài: /dong-y/<token>.
Mỗi mục đích một ô, không đánh dấu sẵn (Luật 91/2025 Đ9.4a; NĐ 356/2025 Đ6.3). Lưu thời điểm, IP, trình duyệt."""
from odoo import http, _
from odoo.http import request


class AtsImportConsentController(http.Controller):

    def _render(self, cand, state, **extra):
        consent = request.env['sapiones.consent.text'].sudo()._get_active()
        return request.render('sapiones_ats.import_consent_page', dict({
            'cand': cand, 'state': state, 'consent': consent,
            'company': (cand and cand.company_id) or request.env.company,
            'token': cand and cand.sudo().import_consent_token or '',
            'keep_days': consent.retention_days or 180, 'error': None,
        }, **extra))

    def _get(self, token):
        c = request.env['sapiones.candidate'].sudo()._by_import_consent_token(token)
        if not c:
            return None, 'invalid'
        return c, c.import_consent_state

    @http.route('/dong-y/<string:token>', type='http', auth='public', methods=['GET'], sitemap=False)
    def page(self, token, **kw):
        c, st = self._get(token)
        return self._render(c, st)

    @http.route('/dong-y/<string:token>/gui', type='http', auth='public', methods=['POST'], sitemap=False)
    def submit(self, token, **post):
        c, st = self._get(token)
        if st != 'pending':
            return self._render(c, st)
        hr = request.httprequest
        if post.get('action') == 'refuse':
            c._refuse_import_consent('refused')
            return self._render(c, 'refused')
        if not post.get('purpose_job'):
            return self._render(c, st, error=_('Để công ty xét hồ sơ, bạn cần chọn ô đầu tiên. '
                                                'Nếu không muốn, bấm "Không đồng ý, xoá hồ sơ của tôi".'))
        c._give_import_consent(keep=bool(post.get('purpose_keep')), ai=bool(post.get('purpose_ai')),
                               ip=hr.remote_addr, ua=hr.headers.get('User-Agent'))
        return self._render(c, 'given')
