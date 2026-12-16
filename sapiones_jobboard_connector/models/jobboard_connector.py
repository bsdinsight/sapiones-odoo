import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.addons.sapiones_ats.models.outbound import check_outbound, outbound_allowed

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

_logger = logging.getLogger(__name__)

EMP_TYPES = [
    ('full_time', 'Toàn thời gian'), ('part_time', 'Bán thời gian'),
    ('temporary', 'Thời vụ'), ('remote', 'Remote'),
]
LEVELS = [
    ('intern', 'Thực tập sinh'), ('staff', 'Nhân viên'), ('lead', 'Trưởng nhóm'),
    ('manager', 'Quản lý'), ('director', 'Giám đốc'),
]


class JobboardConnector(models.Model):
    _name = 'sapiones.jobboard.connector'
    _description = 'Kết nối Trang tuyển dụng (tuyendung.sapiones.com)'

    name = fields.Char(default='Kết nối Trang tuyển dụng')
    url = fields.Char(string='Địa chỉ API', default='https://api.sapiones.com', required=True)
    org_token = fields.Char(string='Token kết nối', readonly=True, copy=False)
    company_slug = fields.Char(string='Mã công ty', readonly=True, copy=False)
    connected = fields.Boolean(string='Đã kết nối', compute='_compute_connected')
    last_pull = fields.Datetime(string='Lần kéo hồ sơ gần nhất', readonly=True)
    last_consent_sync = fields.Char(string='Mốc đồng bộ đồng ý', readonly=True)

    @api.depends('org_token')
    def _compute_connected(self):
        for r in self:
            r.connected = bool(r.org_token)

    @api.model
    def _get(self):
        rec = self.sudo().search([], limit=1)
        return rec or self.sudo().create({})

    # ---------- HTTP ----------
    def _api(self, method, path, payload=None, token=None, timeout=30):
        self.ensure_one()
        check_outbound(self.env, 'jobboard')
        if requests is None:
            raise UserError(_('Máy chủ thiếu thư viện Python "requests".'))
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        u = (self.url or '').rstrip('/') + path
        try:
            if method == 'GET':
                return requests.get(u, headers=headers, timeout=timeout)
            return requests.post(u, json=payload or {}, headers=headers, timeout=timeout)
        except Exception as e:
            raise UserError(_('Không kết nối được Trang tuyển dụng: %s') % e)

    # ---------- register / token ----------
    @api.model
    def _connect_token(self):
        """connect_token do bước "Kết nối Sapiones (miễn phí)" (sapiones_license) lưu, dùng chung cho sàn và AI."""
        Lic = self.env['sapiones.license'].sudo()
        if hasattr(Lic, '_connect_token'):
            return Lic._connect_token() or ''
        return self.env['ir.config_parameter'].sudo().get_param('sapiones_license.connect_token') or ''

    @api.model
    def _connect_wizard_action(self):
        """Action mở bước "Kết nối Sapiones (miễn phí)" của sapiones_license, nếu có."""
        Lic = self.env['sapiones.license'].sudo()
        if hasattr(Lic, 'action_open_connect'):
            return Lic.action_open_connect()
        return False

    def _can_register(self):
        lic = self.env['sapiones.license'].sudo()._get()
        return bool(lic.license_key or self._connect_token())

    def action_register(self):
        """Người dùng chủ động bấm kết nối = đồng ý đồng bộ với sàn: bật công tắc gửi ra ngoài 'jobboard'."""
        self.env['ir.config_parameter'].sudo().set_param('sapiones_ats.allow_jobboard', '1')
        return self._jb_register()

    def _jb_register(self):
        """Lấy org-token của sàn. Có mã bản quyền thì đi đường cũ; không có thì dùng connect_token
        (kết nối Sapiones một lần, OTP email do register.sapiones.com làm)."""
        self.ensure_one()
        lic = self.env['sapiones.license'].sudo()._get()
        if lic.license_key:
            r = self._api('POST', '/api/connector/register', {'license_key': lic.license_key})
        else:
            token = self._connect_token()
            if not token:
                act = self._connect_wizard_action()
                if act:
                    return act
                raise UserError(_('Chưa kết nối Sapiones. Vào Cài đặt › Gói dịch vụ Sapiones, bấm "Kết nối Sapiones (miễn phí)" '
                                  'rồi đăng tin lại.'))
            r = self._api('POST', '/api/connector/register-by-connect',
                          {'connect_token': token, 'instance_id': self.env['ir.config_parameter'].sudo()
                           .get_param('database.uuid') or ''})
        if r.status_code != 200:
            raise UserError(self._err_msg(r, _('Kết nối sàn tuyển dụng thất bại')))
        d = r.json()
        self.write({'org_token': d.get('org_token'), 'company_slug': d.get('company_slug')})
        return True

    def action_disconnect(self):
        """Ngắt kết nối sàn ở máy này (tin đã đăng vẫn còn trên sàn cho tới khi gỡ)."""
        self.write({'org_token': False, 'company_slug': False})
        return True

    @api.model
    def _err_msg(self, r, prefix):
        try:
            d = r.json()
        except Exception:
            d = {}
        msg = d.get('error') if isinstance(d.get('error'), str) else (d.get('error') or {}).get('message')
        if r.status_code in (429, 401, 503) and msg:
            return msg
        return '%s (%s): %s' % (prefix, r.status_code, msg or (r.text or '')[:200])

    def _ensure_token(self):
        self.ensure_one()
        if not self.org_token:
            if not self._can_register():
                raise UserError(_('Chưa kết nối Sapiones. Vào Cài đặt › Gói dịch vụ Sapiones, bấm "Kết nối Sapiones (miễn phí)" '
                                  'rồi đăng tin lại.'))
            self._jb_register()
        return self.org_token

    # ---------- push / close job ----------
    def _push(self, req):
        self.ensure_one()
        token = self._ensure_token()
        payload = req._jb_payload()
        r = self._api('POST', '/api/jobs', payload, token=token)
        if r.status_code == 401:               # token hỏng/thu hồi -> đăng ký lại 1 lần
            self.org_token = False
            r = self._api('POST', '/api/jobs', payload, token=self._ensure_token())
        if r.status_code not in (200, 201):
            raise UserError(self._err_msg(r, _('Đăng tin thất bại')))
        d = r.json()
        req.write({'jb_published': True, 'jb_slug': d.get('slug'), 'jb_last_sync': fields.Datetime.now()})
        return True

    def _close(self, req):
        self.ensure_one()
        token = self._ensure_token()
        r = self._api('POST', '/api/jobs/%s/close' % req.id, {}, token=token)
        if r.status_code == 200:
            req.write({'jb_published': False})
        return True

    def _profile_vals(self, p):
        """Hồ sơ ứng viên nhập trên app (sàn) → trường ứng viên ATS. Địa chỉ theo địa giới mới (mã tỉnh/phường)."""
        if not p:
            return {}
        vals = {'jb_gender': p.get('gender') if p.get('gender') in ('male', 'female', 'other') else False,
                'jb_street': ((p.get('address') or {}).get('street') or '')[:200] or False}
        try:
            vals['jb_birth_date'] = fields.Date.to_date(p['birth_date']) if p.get('birth_date') else False
        except Exception:
            pass
        addr = p.get('address') or {}
        if addr.get('province_code'):
            st = self.env['res.country.state'].sudo().search(
                [('country_id.code', '=', 'VN'), ('code', '=', addr['province_code'])], limit=1)
            if st:
                vals['home_state_id'] = st.id
                if addr.get('ward_code'):
                    wd = self.env['frm.vn.ward'].sudo().search(
                        [('state_id', '=', st.id), ('code', '=', addr['ward_code'])], limit=1)
                    vals['home_ward_id'] = wd.id or False
        lines = []
        if p.get('summary'):
            lines.append(p['summary'])
        for x in p.get('experiences') or []:
            when = ' – '.join(v for v in (x.get('from'), x.get('to') or _('nay')) if v)
            lines.append('• %s%s%s%s' % (x.get('title') or '', ' · ' + x['company'] if x.get('company') else '',
                                         ' (%s)' % when if x.get('from') else '',
                                         ': ' + x['description'] if x.get('description') else ''))
        vals['jb_experience'] = '\n'.join(lines) or False
        return vals

    # ---------- pull applications (cron) ----------
    @api.model
    def _cron_pull(self):
        self._get()._pull()

    def _pull(self):
        self.ensure_one()
        if not self.org_token or not outbound_allowed(self.env, 'jobboard'):
            return 0
        r = self._api('GET', '/api/applications', token=self.org_token)
        if r.status_code != 200:
            _logger.warning('Job board pull thất bại: %s', r.status_code)
            return 0
        items = r.json().get('items', [])
        Cand = self.env['sapiones.candidate'].sudo()
        Req = self.env['sapiones.recruitment.requisition'].sudo()
        created = 0
        for a in items:
            if not a.get('id') or Cand.search_count([('jb_application_id', '=', a['id'])]):
                continue
            ref = str(a.get('job_source_ref') or '')
            req = Req.browse(int(ref)).exists() if ref.isdigit() else Req.browse()
            vals = {
                'name': a.get('name') or _('Ứng viên'),
                'email': a.get('email') or False,
                'phone': a.get('phone') or False,
                'source': 'jobboard',
                'jb_application_id': a['id'],
                'note': ('<p>%s</p>' % a['cover_letter']) if a.get('cover_letter') else False,
            }
            if req:
                vals['requisition_id'] = req.id
            if a.get('cv_base64'):
                vals['cv'] = a['cv_base64']
                vals['cv_filename'] = a.get('cv_filename') or 'cv.pdf'
            vals.update(self._profile_vals(a.get('profile')))
            vals.update(self._consent_vals(a.get('consent')))
            if a.get('withdrawn') or (a.get('consent') and 'apply' not in a['consent'].get('purposes', [])):
                continue    # ứng viên đã rút trước khi công ty kéo về: không tạo hồ sơ
            Cand.create(vals)
            created += 1
        self.last_pull = fields.Datetime.now()
        if created:
            _logger.info('Job board: đã kéo %s hồ sơ ứng viên mới.', created)
        self._sync_consent()
        return created

    @api.model
    def _consent_vals(self, c):
        """Lựa chọn đồng ý trên sàn → hồ sơ công ty (Luật 91/2025 Đ9.4a: từng mục đích)."""
        if not c:
            return {}
        p = c.get('purposes') or []
        at = c.get('at')
        return {'consent_ai': 'ai' in p, 'consent_keep': 'talent_pool' in p, 'consent_keep_asked': True,
                'consent_at': at.replace('T', ' ').rstrip('Z') if at else False,
                'jb_consent_version': c.get('version'), 'jb_consent_text': c.get('text')}

    def _sync_consent(self):
        """Ứng viên đổi lựa chọn / rút hồ sơ trên sàn → áp vào hồ sơ đã kéo về."""
        self.ensure_one()
        q = '/api/connector/consent-updates' + (('?since=' + self.last_consent_sync) if self.last_consent_sync else '')
        r = self._api('GET', q, token=self.org_token)
        if r.status_code != 200:
            return 0
        Cand = self.env['sapiones.candidate'].sudo().with_context(active_test=False)
        n = 0
        for it in r.json().get('items', []):
            c = Cand.search([('jb_application_id', '=', it['id']), ('anonymized_at', '=', False)], limit=1)
            self.last_consent_sync = it['changed_at']
            if not c:
                continue
            cs = it.get('consent') or {}
            if it.get('withdrawn') or 'apply' not in (cs.get('purposes') or []):
                c._withdraw_by_candidate()
            else:
                new = {k: v for k, v in self._consent_vals(cs).items() if k != 'consent_at'}
                if all(c[k] == v for k, v in new.items() if k in ('consent_ai', 'consent_keep', 'jb_consent_version')):
                    continue    # mốc trùng giây được gửi lại: đã áp
                c.sudo().write(new)
                c.message_post(body=_('Ứng viên đổi lựa chọn đồng ý trên sàn: %s') % ', '.join(cs.get('purposes') or []),
                               message_type='notification')
            n += 1
        return n


class SapionesLicenseJobboard(models.Model):
    _inherit = 'sapiones.license'

    def _after_connect(self):
        """Gọi ngay sau khi "Kết nối Sapiones (miễn phí)" xác minh xong: lấy luôn org-token của sàn để khách
        chỉ nhập mã một lần. Sàn lỗi thì chỉ ghi log, không làm hỏng việc kết nối (AI vẫn dùng được)."""
        res = super()._after_connect() if hasattr(super(), '_after_connect') else None
        conn = self.env['sapiones.jobboard.connector']._get()
        try:
            with self.env.cr.savepoint():
                conn.action_register()
        except Exception as e:
            _logger.warning('Jobboard: chưa lấy được token sàn sau khi kết nối Sapiones: %s', e)
        return res
