import base64
import json
import logging
import urllib.error
import urllib.request

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

SUPPORT_URL_DEFAULT = 'https://register.sapiones.com/v1/support/ticket'
MAX_TOTAL = 10 * 1024 * 1024
UA = 'Sapiones-Workspace/19.0 (+https://sapiones.com)'


class SapionesSupportRequest(models.Model):
    """Yêu cầu hỗ trợ gửi BSD. Workspace SaaS gửi qua register.sapiones.com, BSD nhận thành
    ticket trên bsdinsight.com (trang Cây tài liệu 1498, mục 3.5)."""
    _name = 'sapiones.support.request'
    _description = 'Yêu cầu hỗ trợ'
    _order = 'create_date desc'
    _rec_name = 'subject'

    subject = fields.Char(string='Tiêu đề', required=True)
    description = fields.Text(string='Mô tả', required=True,
        help='Bạn đang làm gì, ở màn hình nào, hệ thống báo gì. Có ảnh chụp màn hình càng tốt.')
    priority = fields.Selection([
        ('low', 'Thấp'), ('medium', 'Bình thường'), ('high', 'Cao'), ('urgent', 'Khẩn cấp'),
    ], string='Mức độ', default='medium', required=True)
    attachment_ids = fields.Many2many('ir.attachment', string='Tệp đính kèm')
    state = fields.Selection([('draft', 'Nháp'), ('sent', 'Đã gửi')], default='draft', readonly=True,
                             string='Trạng thái')
    ticket_number = fields.Char(string='Mã yêu cầu', readonly=True, copy=False)
    portal_url = fields.Char(string='Theo dõi trên cổng BSD', readonly=True, copy=False)
    sent_at = fields.Datetime(string='Ngày gửi', readonly=True, copy=False)
    user_id = fields.Many2one('res.users', string='Người gửi', default=lambda s: s.env.user, readonly=True)

    def _payload(self):
        self.ensure_one()
        files, total = [], 0
        for att in self.attachment_ids.sudo():
            raw = base64.b64decode(att.datas or b'')
            total += len(raw)
            if total > MAX_TOTAL:
                raise UserError(_('Tệp đính kèm vượt 10 MB. Vui lòng bớt tệp hoặc nén ảnh.'))
            files.append({'name': att.name, 'mimetype': att.mimetype or 'application/octet-stream',
                          'datas': att.datas.decode() if isinstance(att.datas, bytes) else att.datas})
        if len(files) > 10:
            raise UserError(_('Tối đa 10 tệp đính kèm.'))
        Lic = self.env['sapiones.license'].sudo()
        lic = Lic._get()
        mods = self.env['ir.module.module'].sudo().search(
            [('name', 'like', 'sapiones_%'), ('state', '=', 'installed')])
        return {
            'tenant': self.env.cr.dbname,
            'token': Lic._param('tenant_token') or '',
            'subject': self.subject,
            'description': self.description,
            'priority': self.priority,
            'requester_email': self.user_id.email or self.user_id.login or '',
            'requester_name': self.user_id.name or '',
            'attachments': files,
            'context': {
                'người gửi': '%s <%s>' % (self.user_id.name, self.user_id.login),
                'công ty': self.env.company.name,
                'gói': dict(lic._fields['saas_state'].selection).get(lic.saas_state, ''),
                'người quản trị / người dùng': '%s / %s' % (lic.admin_count, lic.mobile_count),
                'module': ', '.join('%s %s' % (m.name, m.latest_version or '') for m in mods),
            },
        }

    def action_send(self):
        for rec in self:
            if rec.state == 'sent':
                continue
            Lic = self.env['sapiones.license'].sudo()
            if not Lic._is_saas():
                raise UserError(_('Bản cài riêng: vui lòng gửi yêu cầu tại https://bsdinsight.com/my/tickets '
                                  'hoặc email info@bsdinsight.com.'))
            url = Lic._param('support_url') or SUPPORT_URL_DEFAULT
            req = urllib.request.Request(url, data=json.dumps(rec._payload()).encode(), method='POST',
                                         headers={'Content-Type': 'application/json', 'User-Agent': UA})
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    data = json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                try:
                    err = json.loads(e.read().decode()).get('error')
                except ValueError:
                    err = e.code
                _logger.warning('Gửi yêu cầu hỗ trợ lỗi: %s', err)
                raise UserError(_('Chưa gửi được yêu cầu (%s). Vui lòng thử lại sau hoặc email '
                                  'info@bsdinsight.com.') % err)
            except (urllib.error.URLError, OSError, ValueError) as e:
                _logger.warning('Gửi yêu cầu hỗ trợ lỗi mạng: %s', e)
                raise UserError(_('Chưa kết nối được máy chủ Sapiones. Vui lòng thử lại sau hoặc email '
                                  'info@bsdinsight.com.'))
            rec.write({'state': 'sent', 'ticket_number': data.get('ticket_number'),
                       'portal_url': data.get('portal_url') or False, 'sent_at': fields.Datetime.now()})
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'title': _('Đã gửi BSD'),
            'message': _('Mã yêu cầu %s. BSD sẽ phản hồi qua email của bạn.') % (self[:1].ticket_number or ''),
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
        }}
