# -*- coding: utf-8 -*-
"""Đăng tin tự động đa kênh (BRD: "Automatic posting to external job sites or social media" — nice to have).

Kênh tự động:
* facebook_page — Facebook Page của công ty (Graph API)
* jobboard      — trang tuyển dụng trung tâm tuyendung.sapiones.com (cần module sapiones_jobboard_connector)
* feed          — feed XML chuẩn Indeed (/viec-lam/feed.xml): các trang tổng hợp việc làm (Indeed, Jooble,
                  Careerjet...) tự đọc định kỳ sau khi doanh nghiệp đăng ký feed với họ.
Kênh KHÔNG tự động được: nhóm Facebook (Meta khoá Groups API 2024), TopCV / VietnamWorks (không có API đăng tin
công khai), Zalo OA (chưa có tài liệu API được kiểm chứng) → dùng bộ nội dung + flyer + QR để dán tay.
"""
import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .outbound import outbound_allowed

_logger = logging.getLogger(__name__)

CHANNELS = [('facebook_page', 'Facebook Page'), ('jobboard', 'tuyendung.sapiones.com'), ('feed', 'Feed việc làm (XML)')]


class JobPosting(models.Model):
    _name = 'sapiones.job.posting'
    _description = 'Nhật ký đăng tin tuyển dụng'
    _order = 'create_date desc, id desc'

    requisition_id = fields.Many2one('sapiones.recruitment.requisition', required=True, ondelete='cascade', index=True)
    channel = fields.Selection(CHANNELS, string='Kênh', required=True)
    account_id = fields.Many2one('sapiones.posting.account', string='Fanpage', ondelete='set null', index=True)
    state = fields.Selection([('posted', 'Đã đăng'), ('error', 'Lỗi'), ('closed', 'Đã gỡ / đóng')],
                             string='Trạng thái', required=True)
    external_ref = fields.Char(string='Mã trên kênh')
    url = fields.Char(string='Đường dẫn')
    message = fields.Char(string='Chi tiết')
    user_id = fields.Many2one('res.users', string='Người đăng', default=lambda self: self.env.user)
    create_date = fields.Datetime(string='Thời điểm', readonly=True)


class AtsConfig(models.Model):
    _inherit = 'sapiones.ats.config'

    auto_post_on_approve = fields.Boolean(string='Tự đăng tin khi yêu cầu tuyển dụng được duyệt', default=False)
    post_facebook = fields.Boolean(string='Đăng fanpage Facebook', default=True)
    post_jobboard = fields.Boolean(string='Đăng tuyendung.sapiones.com', default=True)
    feed_enabled = fields.Boolean(string='Bật feed việc làm (XML)', default=False,
        help='Tin đã duyệt tự xuất hiện ở /viec-lam/feed.xml; tin đóng tự biến mất.')
    feed_url = fields.Char(string='Địa chỉ feed', compute='_compute_feed_url')

    def _compute_feed_url(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for c in self:
            c.feed_url = '%s/viec-lam/feed.xml' % base


class SapionesRequisition(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    posting_ids = fields.One2many('sapiones.job.posting', 'requisition_id', string='Nhật ký đăng tin')
    posting_account_ids = fields.Many2many('sapiones.posting.account', 'sapiones_requisition_posting_account_rel',
                                           'requisition_id', 'account_id', string='Đăng lên fanpage',
                                           help='Để trống = tự gợi ý: fanpage chung + fanpage của người yêu cầu, '
                                                'khớp vùng / cửa hàng của tin.')
    suggested_account_ids = fields.Many2many('sapiones.posting.account', compute='_compute_suggested_accounts',
                                             string='Fanpage gợi ý')

    @api.depends('store_ids', 'requested_by', 'company_id')
    def _compute_suggested_accounts(self):
        for r in self:
            r.suggested_account_ids = self.env['sapiones.posting.account']._suggest(r)
    in_feed = fields.Boolean(string='Có trong feed việc làm', default=True,
                             help='Bỏ chọn nếu không muốn tin này xuất hiện ở feed XML.')

    # ---------------------------------------------------------------- từng kênh
    def _post_facebook(self, account):
        """Đăng 1 fanpage, trả về (mã bài, link). Lỗi → UserError."""
        pid, url = account._post(self, self._fb_message())
        self.sudo().write({'fb_post_id': pid, 'fb_posted_at': fields.Datetime.now()})
        return pid, url

    def _post_jobboard(self):
        if 'sapiones.jobboard.connector' not in self.env:
            raise UserError(_('Chưa cài module kết nối tuyendung.sapiones.com.'))
        conn = self.env['sapiones.jobboard.connector'].sudo()._get()
        conn._push(self)
        slug = self.jb_slug or ''
        return slug, 'https://tuyendung.sapiones.com/viec-lam/%s/' % slug if slug else False

    def _distribute(self, auto=False):
        """Đăng lên các kênh tự động đang bật. Lỗi một kênh không chặn kênh khác; mọi kết quả ghi nhật ký."""
        cfg = self.env['sapiones.ats.config']._get(self.company_id)
        Log = self.env['sapiones.job.posting'].sudo()
        results = []
        for r in self:
            todo = []                           # (kênh, fanpage hoặc rỗng, hàm đăng)
            if cfg.post_facebook and outbound_allowed(self.env, 'facebook'):
                for acc in r._fb_accounts():
                    todo.append(('facebook_page', acc, lambda acc=acc, r=r: r._post_facebook(acc)))
            if cfg.post_jobboard and outbound_allowed(self.env, 'jobboard') and 'sapiones.jobboard.connector' in self.env:
                todo.append(('jobboard', self.env['sapiones.posting.account'], r._post_jobboard))
            for channel, acc, fn in todo:
                if r.posting_ids.filtered(lambda p: p.channel == channel and p.account_id == acc and p.state == 'posted'):
                    continue                    # đã đăng rồi → không đăng trùng
                try:
                    ref, url = fn()
                    Log.create({'requisition_id': r.id, 'channel': channel, 'account_id': acc.id or False,
                                'state': 'posted', 'external_ref': ref or False, 'url': url or False,
                                'message': _('Tự đăng khi duyệt') if auto else _('Đăng thủ công')})
                    results.append((channel, True, acc.name))
                except Exception as e:           # kênh lỗi: ghi lại, không làm hỏng việc duyệt tin
                    _logger.info('ATS đăng tin %s lỗi (YCTD #%s): %s', channel, r.id, e)
                    Log.create({'requisition_id': r.id, 'channel': channel, 'account_id': acc.id or False,
                                'state': 'error', 'message': str(e)[:250]})
                    results.append((channel, False, acc.name))
            if cfg.feed_enabled and r.in_feed and not r.posting_ids.filtered(
                    lambda p: p.channel == 'feed' and p.state == 'posted'):
                Log.create({'requisition_id': r.id, 'channel': 'feed', 'state': 'posted', 'url': cfg.feed_url,
                            'message': _('Có trong feed việc làm')})
                results.append(('feed', True, False))
        return results

    def action_distribute(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_('Chỉ đăng tin cho yêu cầu tuyển dụng đã duyệt.'))
        res = self._distribute()
        if not res:
            raise UserError(_('Chưa bật kênh đăng tự động nào (Facebook Page / tuyendung.sapiones.com / feed) '
                              'hoặc tin đã được đăng ở mọi kênh. Xem Cấu hình tuyển dụng.'))
        label = lambda c, n: '%s%s' % (dict(CHANNELS)[c], (' "%s"' % n) if n else '')
        ok = [label(c, n) for c, s, n in res if s]
        bad = [label(c, n) for c, s, n in res if not s]
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'warning' if bad else 'success', 'title': _('Đăng tin đa kênh'), 'sticky': bool(bad),
            'message': _('Thành công: %(o)s. Lỗi: %(b)s — xem tab Đăng tin.', o=', '.join(ok) or '—', b=', '.join(bad) or '—')}}

    def action_approve(self):
        res = super().action_approve()
        cfg = self.env['sapiones.ats.config']._get()
        if cfg.auto_post_on_approve:
            self._distribute(auto=True)
        return res

    def action_close(self):
        res = super().action_close()
        Log = self.env['sapiones.job.posting'].sudo()
        for r in self:
            for p in r.posting_ids.filtered(lambda p: p.state == 'posted'):
                note = _('Tin đã đóng')
                if p.channel == 'jobboard' and 'sapiones.jobboard.connector' in self.env:
                    try:
                        self.env['sapiones.jobboard.connector'].sudo()._get()._close(r)
                    except Exception as e:
                        note = _('Không gỡ được trên tuyendung.sapiones.com: %s') % str(e)[:150]
                elif p.channel == 'facebook_page':
                    note = _('Tin đã đóng — bài Facebook vẫn còn, form ứng tuyển báo "không nhận hồ sơ"')
                elif p.channel == 'feed':
                    note = _('Đã rút khỏi feed việc làm')
                Log.create({'requisition_id': r.id, 'channel': p.channel, 'account_id': p.account_id.id,
                            'state': 'closed', 'external_ref': p.external_ref, 'message': note})
        return res
