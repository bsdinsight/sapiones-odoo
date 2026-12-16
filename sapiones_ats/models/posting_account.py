# -*- coding: utf-8 -*-
"""Tài khoản đăng tin — nhiều fanpage tuyển dụng cho một công ty.

* Mỗi fanpage là một bản ghi: của chung công ty (chủ sở hữu trống) hoặc của riêng một người tuyển dụng.
* Gắn fanpage qua nút "Kết nối Facebook" (ứng dụng Meta chung do BSD đăng ký — xem controllers/facebook.py) hoặc
  dán Page ID + page access token thủ công.
* Mỗi fanpage có một kênh ứng tuyển riêng (?src=fb-<page id>) → báo cáo biết trang nào mang về ứng viên.
* Yêu cầu tuyển dụng chọn fanpage để đăng; để trống = gợi ý theo vùng / cửa hàng + fanpage của người yêu cầu.
* Nhóm Facebook: Meta đã khoá Groups API (2024) → không tự đăng được, vẫn dán tay.
"""
import logging

import requests

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .outbound import check_outbound, outbound_allowed

_logger = logging.getLogger(__name__)

GRAPH = 'https://graph.facebook.com/%s/%s'


def graph_version(env):
    return env['ir.config_parameter'].sudo().get_param('sapiones_ats.meta_graph_version') or 'v21.0'


class PostingAccount(models.Model):
    _name = 'sapiones.posting.account'
    _description = 'Tài khoản đăng tin (fanpage tuyển dụng)'
    _order = 'company_id, owner_id desc, name'

    name = fields.Char(string='Tên trang', required=True)
    kind = fields.Selection([('facebook_page', 'Facebook Page')], string='Loại', required=True,
                            default='facebook_page')
    company_id = fields.Many2one('res.company', string='Công ty', required=True, default=lambda self: self.env.company,
                                 index=True)
    owner_id = fields.Many2one('res.users', string='Của người dùng', index=True,
                               help='Để trống = fanpage chung của công ty, mọi HR đều dùng được.')
    is_shared = fields.Boolean(string='Dùng chung', compute='_compute_shared', store=True)
    region_ids = fields.Many2many('sapiones.store.region', 'sapiones_posting_account_region_rel', 'account_id',
                                  'region_id', string='Phụ trách vùng',
                                  help='Gợi ý đăng cho yêu cầu tuyển dụng của các vùng này. Để trống = mọi vùng.')
    store_ids = fields.Many2many('sapiones.store', 'sapiones_posting_account_store_rel', 'account_id', 'store_id',
                                 string='Phụ trách cửa hàng', help='Để trống = mọi cửa hàng (trong vùng phụ trách).')
    page_id = fields.Char(string='Page ID', required=True)
    page_token = fields.Char(string='Page access token', groups='hr.group_hr_user', copy=False)
    page_url = fields.Char(string='Đường dẫn trang', compute='_compute_page_url')
    picture_url = fields.Char(string='Ảnh đại diện')
    channel_id = fields.Many2one('sapiones.apply.channel', string='Kênh ứng tuyển', readonly=True, copy=False,
                                 help='Link ứng tuyển đăng trên trang này mang mã ?src=<mã kênh>.')
    token_state = fields.Selection([('ok', 'Hoạt động'), ('error', 'Lỗi — cần kết nối lại'), ('unknown', 'Chưa kiểm tra')],
                                   string='Tình trạng', default='unknown', readonly=True)
    last_check = fields.Datetime(string='Kiểm tra lúc', readonly=True)
    last_error = fields.Char(string='Lỗi gần nhất', readonly=True)
    connected_via = fields.Selection([('oauth', 'Đăng nhập Facebook'), ('manual', 'Nhập tay')], string='Gắn bằng',
                                     default='manual', readonly=True)
    active = fields.Boolean(string='Đang dùng', default=True)
    posting_count = fields.Integer(string='Số tin đã đăng', compute='_compute_posting_count')

    _page_company_uniq = models.Constraint('unique(kind, page_id, company_id)', 'Fanpage này đã được gắn trong công ty.')

    @api.depends('owner_id')
    def _compute_shared(self):
        for a in self:
            a.is_shared = not a.owner_id

    @api.depends('page_id')
    def _compute_page_url(self):
        for a in self:
            a.page_url = a.page_id and 'https://www.facebook.com/%s' % a.page_id

    def _compute_posting_count(self):
        data = self.env['sapiones.job.posting'].sudo()._read_group(
            [('account_id', 'in', self.ids), ('state', '=', 'posted')], ['account_id'], ['__count'])
        counts = {a.id: n for a, n in data}
        for a in self:
            a.posting_count = counts.get(a.id, 0)

    # ---------------------------------------------------------------- kênh ứng tuyển riêng
    def _ensure_channel(self):
        Channel = self.env['sapiones.apply.channel'].sudo().with_context(active_test=False)
        for a in self:
            code = 'fb-%s' % a.page_id
            ch = a.channel_id or Channel.search([('code', '=', code)], limit=1)
            vals = {'name': 'Facebook — %s' % a.name, 'code': code, 'source': 'social', 'active': True}
            if ch:
                ch.write(vals)
            else:
                ch = Channel.create(vals)
            if a.channel_id != ch:
                a.sudo().channel_id = ch

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        recs._ensure_channel()
        return recs

    def write(self, vals):
        res = super().write(vals)
        if {'name', 'page_id'} & set(vals):
            self._ensure_channel()
        return res

    # ---------------------------------------------------------------- Graph API
    def _graph(self, method, path, **params):
        self.ensure_one()
        check_outbound(self.env, 'facebook')
        token = self.sudo().page_token
        if not token:
            raise UserError(_('Fanpage "%s" chưa có page access token — bấm Kết nối Facebook.') % self.name)
        try:
            r = requests.request(method, GRAPH % (graph_version(self.env), path),
                                 **({'data': dict(params, access_token=token)} if method == 'POST'
                                    else {'params': dict(params, access_token=token)}), timeout=20)
            data = r.json()
        except Exception as e:
            raise UserError(_('Không kết nối được Facebook: %s') % e)
        if r.status_code >= 400 or 'error' in data:
            err = data.get('error') or {}
            if err.get('code') in (190, 102, 10, 200):          # token hết hạn / thu hồi / thiếu quyền
                self.sudo().write({'token_state': 'error', 'last_error': (err.get('message') or '')[:250],
                                   'last_check': fields.Datetime.now()})
            raise UserError(_('Facebook từ chối (%(n)s): %(m)s', n=self.name, m=err.get('message') or r.text[:300]))
        return data

    def action_check(self):
        for a in self:
            try:
                data = a._graph('GET', a.page_id, fields='name,link,picture{url}')
            except UserError as e:
                a.sudo().write({'token_state': 'error', 'last_error': str(e)[:250], 'last_check': fields.Datetime.now()})
                if len(self) == 1:
                    raise
                continue
            a.sudo().write({'token_state': 'ok', 'last_error': False, 'last_check': fields.Datetime.now(),
                            'name': data.get('name') or a.name,
                            'picture_url': ((data.get('picture') or {}).get('data') or {}).get('url') or a.picture_url})
        if len(self) == 1:
            return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
                'type': 'success', 'title': _('Fanpage'), 'message': _('"%s" kết nối tốt.') % self.name}}
        return True

    def _post(self, requisition, message):
        """Đăng 1 bài lên trang; link ứng tuyển mang mã kênh riêng của trang. Trả về (mã bài, link bài)."""
        self.ensure_one()
        self._ensure_channel()
        link = '%s?src=%s' % (requisition.apply_url, self.channel_id.code)
        data = self._graph('POST', '%s/feed' % self.page_id, message=message.replace('{link}', link), link=link)
        self.sudo().write({'token_state': 'ok', 'last_error': False, 'last_check': fields.Datetime.now()})
        pid = data.get('id') or ''
        return pid, 'https://www.facebook.com/%s' % pid if pid else False

    @api.model
    def _suggest(self, requisition):
        """Fanpage gợi ý cho 1 yêu cầu: trang chung + trang của người yêu cầu, khớp vùng / cửa hàng (nếu có giới hạn)."""
        user = requisition.requested_by or self.env.user
        accs = self.sudo().search([('company_id', '=', requisition.company_id.id), ('kind', '=', 'facebook_page'),
                                   '|', ('owner_id', '=', False), ('owner_id', '=', user.id)])
        stores = requisition._apply_stores()
        regions = stores.mapped('region_id')
        return accs.filtered(lambda a: (not a.store_ids or a.store_ids & stores)
                             and (not a.region_ids or a.region_ids & regions))

    def action_open_connect(self):
        return {'type': 'ir.actions.act_url', 'target': 'self', 'url': '/sapiones/facebook/connect'}


class AtsAudit(models.Model):
    _inherit = 'sapiones.ats.audit'

    action = fields.Selection(selection_add=[('config', 'Cấu hình kết nối')], ondelete={'config': 'cascade'})


class AtsConfig(models.Model):
    _inherit = 'sapiones.ats.config'

    meta_app_ready = fields.Boolean(string='Ứng dụng Meta của Sapiones', compute='_compute_meta_app')
    posting_account_count = fields.Integer(string='Số fanpage', compute='_compute_meta_app')

    def _compute_meta_app(self):
        icp = self.env['ir.config_parameter'].sudo()
        ready = bool(icp.get_param('sapiones_ats.meta_app_id') and icp.get_param('sapiones_ats.meta_app_secret')
                     and outbound_allowed(self.env, 'facebook'))
        for c in self:
            c.meta_app_ready = ready
            c.posting_account_count = self.env['sapiones.posting.account'].sudo().search_count(
                [('company_id', '=', c.company_id.id)])

    def action_open_posting_accounts(self):
        return self.env['ir.actions.act_window']._for_xml_id('sapiones_ats.action_posting_account')
