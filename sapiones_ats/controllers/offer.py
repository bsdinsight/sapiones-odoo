# -*- coding: utf-8 -*-
"""Trang mời nhận việc (BRD FR6.2–6.5): link bảo mật có hạn, ứng viên đồng ý / từ chối, tự nhập thông tin
(toàn chữ, không tải giấy tờ). Không cần tài khoản — mã trên link là khoá truy cập."""
from odoo import http, _
from odoo.http import request

from ..models.vn_address import ward_label


class AtsOfferController(http.Controller):

    def _render(self, cand, state, **extra):
        fields_ = request.env['sapiones.onboard.field'].sudo().search([])
        return request.render('sapiones_ats.offer_page', dict({
            'cand': cand, 'state': state, 'fields': fields_, 'errors': {}, 'post': {},
            'has_vn_address': any(f.input_type == 'vn_address' for f in fields_),
            'provinces': request.env['res.country.state'].sudo().search([('country_id.code', '=', 'VN')], order='name'),
            'token': cand and cand.sudo().offer_token or '',
            'company': (cand and cand.company_id) or request.env.company,
            'onboard_date': cand and cand.onboard_date and cand.onboard_date.strftime('%d/%m/%Y') or '',
            'expires': cand and cand.offer_expires_at and request.env.user._ats_fmt(cand.offer_expires_at) or '',
        }, **extra))

    @http.route('/nhan-viec/<string:token>', type='http', auth='public', methods=['GET'], sitemap=False)
    def page(self, token, **kw):
        cand, state = request.env['sapiones.candidate'].sudo()._offer_by_token(token)
        return self._render(cand, state)

    @http.route('/nhan-viec/<string:token>/dong-y', type='http', auth='public', methods=['POST'], sitemap=False)
    def accept(self, token, **post):
        cand, state = request.env['sapiones.candidate'].sudo()._offer_by_token(token)
        if state != 'sent':
            return self._render(cand, state)
        raw = {}
        for k, v in post.items():
            if k.startswith('f_') and k[2:].isdigit():
                raw[int(k[2:])] = v
        # trường "Địa chỉ VN": ghép Số nhà → Phường/Xã → Tỉnh thành một chuỗi; thiếu phần nào = coi như chưa nhập
        for f in request.env['sapiones.onboard.field'].sudo().search([('input_type', '=', 'vn_address')]):
            st = request.env['res.country.state'].sudo().browse(int(post.get('f_%s_tinh' % f.id) or 0)).exists()
            wd = request.env['frm.vn.ward'].sudo().browse(int(post.get('f_%s_xa' % f.id) or 0)).exists()
            street = (post.get('f_%s_so' % f.id) or '').strip()
            ok = st and wd and wd.state_id == st and street
            raw[f.id] = ', '.join([street, ward_label(wd), st.name]) if ok else ''
        errors = cand._offer_accept(raw)
        if errors:
            return self._render(cand, state, errors=errors, post=post, show_form=True)
        return self._render(cand, 'accepted', just_done=True)

    @http.route('/nhan-viec/<string:token>/tu-choi', type='http', auth='public', methods=['POST'], sitemap=False)
    def decline(self, token, reason=None, **post):
        cand, state = request.env['sapiones.candidate'].sudo()._offer_by_token(token)
        if state == 'sent':
            cand._offer_decline(reason)
            state = 'declined'
        return self._render(cand, state, just_done=True)
