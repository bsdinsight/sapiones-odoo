"""AI qua máy chủ Sapiones (anh Đại chốt 15/12/2026): khách không nhập khoá AI; mọi kênh gọi
provision-api. ATS (và module khác) chỉ gọi các hàm dưới đây, không tự gọi HTTP.

    AI = self.env['sapiones.license'].sudo()
    AI._ai_connected()                         # bool, KHÔNG gọi mạng
    AI._ai_candidate_ref(candidate)            # sha256(db_uuid:id)
    AI._ai_quota()                             # {free_total, free_left, credit_balance, price, buy_url}
    AI._ai_start_interview(ref)                # ứng viên trả lời câu đầu → {'charged': free|credit|already, ...}
    AI._ai_complete(ref, purpose, system, messages, max_tokens=2000)   # → {'text', 'usage'}
    AI._connect_start(email, company, mst='', name='') / _connect_verify(request_id, code) / _connect_disconnect()

Lỗi: SapionesAIError (UserError) có .code (not_connected, bad_token, need_credit, no_credit, rate_limited,
ai_unavailable, too_large, interview_not_started, bad_request, company_exists, otp_wrong, …), .buy_url,
.retry_after, .owner_hint. Giao diện chi tiết: tài liệu ke_hoach_ai_proxy_credit.md, phần GIAO DIỆN PROXY AI.
"""
import hashlib
import json
import logging
import urllib.error
import urllib.request

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

AI_URL_DEFAULT = 'https://register.sapiones.com'
UA = 'Sapiones-Workspace/19.0 (+https://sapiones.com)'   # Cloudflare chặn UA mặc định Python-urllib


class SapionesAIError(UserError):
    def __init__(self, message, code='error', buy_url=None, retry_after=None, owner_hint=None):
        super().__init__(message)
        self.code = code
        self.buy_url = buy_url
        self.retry_after = retry_after
        self.owner_hint = owner_hint


class SapionesLicenseAI(models.Model):
    _inherit = 'sapiones.license'

    ai_free_left = fields.Integer(string='Ứng viên AI miễn phí còn lại', readonly=True, default=10)
    ai_free_total = fields.Integer(readonly=True, default=10)
    ai_credit_balance = fields.Integer(string='Credit AI còn (đ)', readonly=True)
    ai_price = fields.Integer(string='Giá mỗi ứng viên AI (đ)', readonly=True)
    ai_buy_url = fields.Char(string='Mua credit AI', readonly=True)
    ai_quota_at = fields.Datetime(string='Cập nhật credit lúc', readonly=True)
    ai_connected = fields.Boolean(string='Đã kết nối Sapiones', compute='_compute_ai_connected')
    ai_status = fields.Char(string='AI phỏng vấn', compute='_compute_ai_connected')

    def _compute_ai_connected(self):
        connected = self._ai_connected()
        for lic in self:
            lic.ai_connected = connected
            lic.ai_status = (_('Còn %(f)s/%(t)s ứng viên miễn phí · còn %(c)s credit', f=lic.ai_free_left,
                               t=lic.ai_free_total, c='{:,} đ'.format(lic.ai_credit_balance).replace(',', '.'))
                             if connected else _('Chưa kết nối Sapiones'))

    # ── Định danh ──────────────────────────────────────────────────────────
    @api.model
    def _ai_base(self):
        return (self._param('ai_url') or AI_URL_DEFAULT).rstrip('/')

    @api.model
    def _ai_headers(self):
        """Header xác thực theo kênh; None nếu chưa kết nối. Không gọi mạng."""
        if self._is_saas():
            token = self._param('tenant_token')
            return {'Authorization': 'Bearer %s' % token, 'X-Sapiones-Workspace': self.env.cr.dbname} if token else None
        token = self._param('connect_token')
        if token:
            return {'Authorization': 'Bearer %s' % token, 'X-Sapiones-Workspace': self.env.cr.dbname}
        lic = self._get()
        if lic.license_key and lic.state in ('licensed', 'eval'):
            return {'Authorization': 'License %s' % lic.license_key.strip(), 'X-Sapiones-Workspace': self.env.cr.dbname}
        return None

    @api.model
    def _ai_connected(self):
        return bool(self._ai_headers())

    @api.model
    def _ai_candidate_ref(self, candidate):
        cid = candidate if isinstance(candidate, int) else candidate.id
        uuid = self.env['ir.config_parameter'].sudo().get_param('database.uuid') or self.env.cr.dbname
        return hashlib.sha256(('%s:%s' % (uuid, cid)).encode()).hexdigest()

    # ── HTTP ───────────────────────────────────────────────────────────────
    @api.model
    def _ai_request(self, method, path, body=None, auth=True, timeout=30):
        headers = {'Content-Type': 'application/json', 'User-Agent': UA}
        if auth:
            h = self._ai_headers()
            if not h:
                raise SapionesAIError(_('Chưa kết nối Sapiones. Vào Cài đặt › Gói dịch vụ / Bản quyền Sapiones › '
                                        'Kết nối Sapiones (miễn phí).'), code='not_connected')
            headers.update(h)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self._ai_base() + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode())
            except Exception:
                err = {}
            code = err.get('error') or ('ai_unavailable' if e.code >= 500 else 'bad_request')
            raise SapionesAIError(err.get('message') or _('Máy chủ Sapiones trả lỗi %s.') % e.code, code=code,
                                  buy_url=err.get('buy_url'), retry_after=err.get('retry_after'),
                                  owner_hint=err.get('owner_hint'))
        except (urllib.error.URLError, OSError, ValueError) as e:
            _logger.warning('Sapiones AI: không gọi được máy chủ: %s', e)
            raise SapionesAIError(_('Chưa kết nối được máy chủ Sapiones, vui lòng thử lại sau.'),
                                  code='ai_unavailable', retry_after=30)

    @api.model
    def _ai_store(self, q):
        vals = {'ai_quota_at': fields.Datetime.now()}
        for k in ('free_left', 'free_total', 'credit_balance', 'price', 'buy_url'):
            if q.get(k) is not None:
                vals['ai_' + k] = q[k]
        self._get().sudo().write(vals)

    # ── Hàm cho ATS ────────────────────────────────────────────────────────
    @api.model
    def _ai_quota(self):
        q = self._ai_request('GET', '/v1/ai/quota')
        self._ai_store(q)
        return {k: q.get(k) for k in ('free_total', 'free_left', 'credit_balance', 'price', 'buy_url')}

    @api.model
    def _ai_start_interview(self, candidate_ref):
        res = self._ai_request('POST', '/v1/ai/start_interview', {'candidate_ref': candidate_ref})
        self._ai_store(res)
        return res

    @api.model
    def _ai_complete(self, candidate_ref, purpose, system, messages, max_tokens=2000):
        res = self._ai_request('POST', '/v1/ai/complete', {
            'candidate_ref': candidate_ref, 'purpose': purpose, 'system': system or '',
            'messages': messages, 'max_tokens': max_tokens}, timeout=150)
        return {'text': res.get('text') or '', 'usage': res.get('usage') or {}}

    # ── Kết nối Sapiones (miễn phí): bản cài từ Odoo Apps / cài riêng ──────
    @api.model
    def _connect_start(self, email, company, mst='', name=''):
        return self._ai_request('POST', '/v1/connect/start',
                                {'email': email, 'company': company, 'mst': mst or '', 'name': name or ''},
                                auth=False)

    @api.model
    def _connect_verify(self, request_id, code):
        res = self._ai_request('POST', '/v1/connect/verify', {'request_id': request_id, 'code': code}, auth=False)
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('sapiones_license.connect_token', res['connect_token'])
        ICP.set_param('sapiones_license.connect_company_key', res.get('company_key') or '')
        ICP.set_param('sapiones_license.connect_company', res.get('company') or '')
        try:
            self._ai_quota()
        except SapionesAIError:
            pass
        return {'company_key': res.get('company_key'), 'company': res.get('company')}

    @api.model
    def _connect_disconnect(self):
        ICP = self.env['ir.config_parameter'].sudo()
        for k in ('connect_token', 'connect_company_key', 'connect_company'):
            ICP.set_param('sapiones_license.' + k, False)
        return True

    def action_ai_refresh(self):
        self._ai_quota()
        return True

    # SaaS: số liệu AI đi kèm lần đồng bộ 6 giờ
    @api.model
    def _billing_apply(self, data):
        lic = super()._billing_apply(data)
        if 'ai_free_left' in data:
            self._ai_store({k[3:]: v for k, v in data.items() if k.startswith('ai_')})
        return lic
