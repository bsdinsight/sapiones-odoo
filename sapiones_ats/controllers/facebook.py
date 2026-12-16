# -*- coding: utf-8 -*-
"""Gắn fanpage bằng "Đăng nhập Facebook" — ứng dụng Meta CHUNG do BSD đăng ký cho mọi khách Sapiones.

Thông số ứng dụng đặt ở Tham số hệ thống (BSD cấu hình khi dựng môi trường, khách không phải làm):
  sapiones_ats.meta_app_id, sapiones_ats.meta_app_secret, sapiones_ats.meta_graph_version (mặc định v21.0)
Địa chỉ quay về  <web.base.url>/sapiones/facebook/callback  phải có trong "Valid OAuth Redirect URIs" của ứng dụng.

Luồng: /connect → hộp đồng ý của Facebook → /callback (đổi code → token người dùng dài hạn → danh sách trang +
page token) → trang chọn fanpage → /save tạo / cập nhật "Fanpage tuyển dụng". Page token lấy từ token người dùng
dài hạn không hết hạn theo thời gian (chỉ mất khi người dùng đổi mật khẩu / gỡ quyền / rời vai trò quản trị trang).
"""
import logging
import secrets
from urllib.parse import urlencode

import requests

from odoo import http, _
from odoo.addons.sapiones_ats.models.outbound import outbound_allowed
from odoo.http import request

from ..models.posting_account import graph_version

_logger = logging.getLogger(__name__)

SCOPES = 'pages_show_list,pages_manage_posts,pages_read_engagement'
SESSION_KEY = 'sapiones_fb_connect'


class FacebookConnect(http.Controller):

    def _app(self):
        if not outbound_allowed(request.env, 'facebook'):
            return False, False
        icp = request.env['ir.config_parameter'].sudo()
        return icp.get_param('sapiones_ats.meta_app_id'), icp.get_param('sapiones_ats.meta_app_secret')

    def _redirect_uri(self):
        base = request.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        return base + '/sapiones/facebook/callback'

    def _page(self, **kw):
        return request.render('sapiones_ats.fb_connect_page', dict({'company': request.env.company}, **kw))

    def _back_url(self):
        action = request.env.ref('sapiones_ats.action_posting_account', raise_if_not_found=False)
        return '/odoo/action-%s' % action.id if action else '/odoo'

    @http.route('/sapiones/facebook/connect', type='http', auth='user')
    def connect(self, **kw):
        if not request.env.user.has_group('hr.group_hr_user'):
            return self._page(error=_('Chỉ người dùng HR được gắn fanpage tuyển dụng.'), back=self._back_url())
        app_id, secret = self._app()
        if not (app_id and secret):
            return self._page(error=_('Môi trường này chưa được cấu hình ứng dụng Meta của Sapiones. Vui lòng liên hệ '
                                      'BSD — hoặc tạm dán Page ID + page access token thủ công.'), back=self._back_url())
        state = secrets.token_urlsafe(24)
        request.session[SESSION_KEY] = {'state': state, 'uid': request.env.user.id}
        url = 'https://www.facebook.com/%s/dialog/oauth?%s' % (graph_version(request.env), urlencode({
            'client_id': app_id, 'redirect_uri': self._redirect_uri(), 'state': state,
            'scope': SCOPES, 'response_type': 'code'}))
        return request.redirect(url, local=False)

    @http.route('/sapiones/facebook/callback', type='http', auth='user')
    def callback(self, code=None, state=None, error=None, error_description=None, **kw):
        sess = request.session.get(SESSION_KEY) or {}
        back = self._back_url()
        if error:
            return self._page(error=_('Facebook không cấp quyền: %s') % (error_description or error), back=back)
        if not state or state != sess.get('state') or sess.get('uid') != request.env.user.id:
            return self._page(error=_('Phiên kết nối không hợp lệ hoặc đã hết hạn — bấm Kết nối Facebook lại.'),
                              back=back)
        app_id, secret = self._app()
        ver = graph_version(request.env)
        try:
            r = requests.get('https://graph.facebook.com/%s/oauth/access_token' % ver, timeout=20, params={
                'client_id': app_id, 'client_secret': secret, 'redirect_uri': self._redirect_uri(), 'code': code})
            short = r.json().get('access_token')
            if not short:
                raise ValueError((r.json().get('error') or {}).get('message') or r.text[:200])
            r = requests.get('https://graph.facebook.com/%s/oauth/access_token' % ver, timeout=20, params={
                'grant_type': 'fb_exchange_token', 'client_id': app_id, 'client_secret': secret,
                'fb_exchange_token': short})
            long_token = r.json().get('access_token') or short
            pages, url = [], 'https://graph.facebook.com/%s/me/accounts' % ver
            params = {'access_token': long_token, 'fields': 'id,name,access_token,tasks,picture{url}', 'limit': 100}
            while url and len(pages) < 500:
                data = requests.get(url, params=params, timeout=20).json()
                if 'error' in data:
                    raise ValueError(data['error'].get('message'))
                pages += data.get('data') or []
                url, params = (data.get('paging') or {}).get('next'), None
        except Exception as e:
            _logger.info('Kết nối Facebook lỗi: %s', e)
            return self._page(error=_('Không lấy được danh sách fanpage: %s') % e, back=back)
        usable = [p for p in pages if p.get('access_token') and
                  set(p.get('tasks') or ['CREATE_CONTENT']) & {'CREATE_CONTENT', 'MANAGE'}]
        sess['pages'] = [{'id': p['id'], 'name': p.get('name') or p['id'], 'token': p['access_token'],
                          'picture': ((p.get('picture') or {}).get('data') or {}).get('url')} for p in usable]
        request.session[SESSION_KEY] = sess
        existing = request.env['sapiones.posting.account'].sudo().search(
            [('company_id', '=', request.env.company.id), ('page_id', 'in', [p['id'] for p in usable])])
        return self._page(pages=sess['pages'], existing={a.page_id: a for a in existing}, back=back,
                          is_manager=request.env.user.has_group('hr.group_hr_manager'),
                          skipped=len(pages) - len(usable))

    @http.route('/sapiones/facebook/save', type='http', auth='user', methods=['POST'])
    def save(self, **post):
        sess = request.session.get(SESSION_KEY) or {}
        if sess.get('uid') != request.env.user.id or not sess.get('pages'):
            return self._page(error=_('Phiên kết nối đã hết hạn — bấm Kết nối Facebook lại.'), back=self._back_url())
        chosen = set(request.httprequest.form.getlist('page_ids'))
        shared = post.get('shared') == '1' and request.env.user.has_group('hr.group_hr_manager')
        Acc = request.env['sapiones.posting.account'].sudo()
        done = []
        for p in sess['pages']:
            if p['id'] not in chosen:
                continue
            acc = Acc.with_context(active_test=False).search(
                [('company_id', '=', request.env.company.id), ('kind', '=', 'facebook_page'), ('page_id', '=', p['id'])],
                limit=1)
            vals = {'name': p['name'], 'page_token': p['token'], 'picture_url': p.get('picture'), 'active': True,
                    'connected_via': 'oauth', 'token_state': 'ok', 'last_error': False}
            if acc:
                if not shared and acc.owner_id and acc.owner_id != request.env.user \
                        and not request.env.user.has_group('hr.group_hr_manager'):
                    continue                     # trang của người khác: chỉ quản lý mới ghi đè
                acc.write(vals)
            else:
                acc = Acc.create(dict(vals, page_id=p['id'], kind='facebook_page', company_id=request.env.company.id,
                                      owner_id=False if shared else request.env.user.id))
            done.append(acc.name)
        request.session.pop(SESSION_KEY, None)    # không giữ page token trong phiên lâu hơn cần
        request.env['sapiones.ats.audit'].sudo()._log('config', None, note=_('Gắn fanpage: %s') % ', '.join(done)) \
            if done else None
        return self._page(saved=done, back=self._back_url())
