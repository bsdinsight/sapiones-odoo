# -*- coding: utf-8 -*-
"""Kết nối trực tiếp SAP SuccessFactors Employee Central qua OData API v2 (upsert).

Dựng theo tài liệu và hướng dẫn công khai của SAP:
* Endpoint:   https://<API server>/odata/v2/upsert?$format=json   (API server theo data center của khách,
              vd. api4.successfactors.com, api2.sapsf.eu, apisalesdemo8.successfactors.com)
* Xác thực:   OAuth 2.0 SAML Bearer Assertion — khách đăng ký "OAuth2 Client Application" trong SuccessFactors
              (Manage OAuth2 Client Applications) với chứng thư X.509 của Sapiones, cấp API Key (client_id).
              Sapiones tự ký SAML assertion bằng khoá riêng rồi đổi lấy access token ở /oauth/token.
              Basic Authentication chỉ để dự phòng: SAP đã ngừng Basic cho nhiều API (từ 20/11/2026) và
              đang thu hẹp dần — chỉ dùng nếu tenant của khách còn cho phép.
* Thứ tự tạo nhân viên mới (mỗi bước một lần upsert, upsert nên chạy lại an toàn khi lỗi giữa chừng):
              [User] → PerPerson → EmpEmployment → EmpJob → PerPersonal → PerEmail → PerPhone → PerNationalId
              SAP khuyến cáo không upsert User trước khi cần personId → mặc định TẮT bước User.
* Kiểm tra:   GET /odata/v2/FOCompany?$top=1 — kiểm tra xác thực và quyền đọc.

Mã pháp nhân, phòng ban, địa điểm, job code, lý do sự kiện, loại email/điện thoại (mã picklist)... do từng tenant
đặt → đều cấu hình được (Ánh xạ mã + tham số của kết nối). Trường bắt buộc khác nhau theo cấu hình Employee Central
của khách → thêm bằng bảng Ánh xạ trường với đích dạng "EmpJob.<trường>", "PerPersonal.<trường>".
"""
import base64
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests
from lxml import etree

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .hris_connector import parse_date

_logger = logging.getLogger(__name__)

NS_SAML = 'urn:oasis:names:tc:SAML:2.0:assertion'
NS_DS = 'http://www.w3.org/2000/09/xmldsig#'
EXC_C14N = 'http://www.w3.org/2001/10/xml-exc-c14n#'
ENVELOPED = 'http://www.w3.org/2000/09/xmldsig#enveloped-signature'
RSA_SHA256 = 'http://www.w3.org/2001/04/xmldsig-more#rsa-sha256'
SHA256 = 'http://www.w3.org/2001/04/xmlenc#sha256'
SF_PARTY = 'www.successfactors.com'

_TOKENS = {}            # {connector_id: (token, hết hạn epoch)} — dùng lại token trong một lượt đồng bộ


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def sf_date(d):
    """date → '/Date(<ms UTC>)/' (định dạng ngày của OData v2 JSON)."""
    d = parse_date(d)
    if not d:
        return None
    ms = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)
    return '/Date(%d)/' % ms


def _pem_body(pem):
    return ''.join(l.strip() for l in (pem or '').splitlines() if l.strip() and not l.startswith('-----'))


def build_saml_assertion(private_key_pem, certificate_pem, client_id, user_id, token_url,
                         use_username=False, lifetime=600, now=None):
    """SAML 2.0 assertion ký RSA-SHA256 (exclusive c14n, chữ ký bọc trong) theo định dạng SuccessFactors chấp nhận:
    Issuer/Audience www.successfactors.com, NameID = user kỹ thuật, Recipient = <API server>/oauth/token,
    thuộc tính api_key = client_id. Trả về chuỗi XML (bytes)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    now = now or datetime.now(timezone.utc)
    nb, na = now - timedelta(minutes=2), now + timedelta(seconds=lifetime)
    aid = '_' + uuid.uuid4().hex
    S = lambda tag: '{%s}%s' % (NS_SAML, tag)
    D = lambda tag: '{%s}%s' % (NS_DS, tag)

    a = etree.Element(S('Assertion'), nsmap={'saml2': NS_SAML},
                      ID=aid, IssueInstant=_iso(now), Version='2.0')
    etree.SubElement(a, S('Issuer')).text = SF_PARTY
    subj = etree.SubElement(a, S('Subject'))
    etree.SubElement(subj, S('NameID'), Format='urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified').text = user_id
    sc = etree.SubElement(subj, S('SubjectConfirmation'), Method='urn:oasis:names:tc:SAML:2.0:cm:bearer')
    etree.SubElement(sc, S('SubjectConfirmationData'), NotOnOrAfter=_iso(na), Recipient=token_url)
    cond = etree.SubElement(a, S('Conditions'), NotBefore=_iso(nb), NotOnOrAfter=_iso(na))
    etree.SubElement(etree.SubElement(cond, S('AudienceRestriction')), S('Audience')).text = SF_PARTY
    an = etree.SubElement(a, S('AuthnStatement'), AuthnInstant=_iso(now), SessionIndex='_' + uuid.uuid4().hex)
    etree.SubElement(etree.SubElement(an, S('AuthnContext')), S('AuthnContextClassRef')).text = \
        'urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport'
    st = etree.SubElement(a, S('AttributeStatement'))
    for k, v in (('api_key', client_id), ('use_username', 'true' if use_username else 'false')):
        at = etree.SubElement(st, S('Attribute'), Name=k)
        etree.SubElement(at, S('AttributeValue')).text = v

    # chữ ký bọc trong: digest của assertion (chưa có Signature) sau exclusive c14n
    digest = hashes.Hash(hashes.SHA256())
    digest.update(etree.tostring(a, method='c14n', exclusive=True))
    sig = etree.Element(D('Signature'), nsmap={'ds': NS_DS})
    si = etree.SubElement(sig, D('SignedInfo'))
    etree.SubElement(si, D('CanonicalizationMethod'), Algorithm=EXC_C14N)
    etree.SubElement(si, D('SignatureMethod'), Algorithm=RSA_SHA256)
    ref = etree.SubElement(si, D('Reference'), URI='#' + aid)
    tr = etree.SubElement(ref, D('Transforms'))
    etree.SubElement(tr, D('Transform'), Algorithm=ENVELOPED)
    etree.SubElement(tr, D('Transform'), Algorithm=EXC_C14N)
    etree.SubElement(ref, D('DigestMethod'), Algorithm=SHA256)
    etree.SubElement(ref, D('DigestValue')).text = base64.b64encode(digest.finalize()).decode()
    sv = etree.SubElement(sig, D('SignatureValue'))
    if certificate_pem:
        etree.SubElement(etree.SubElement(etree.SubElement(sig, D('KeyInfo')), D('X509Data')),
                         D('X509Certificate')).text = _pem_body(certificate_pem)
    a.insert(1, sig)                                  # ngay sau Issuer (đúng thứ tự schema SAML)

    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    signed = key.sign(etree.tostring(si, method='c14n', exclusive=True), padding.PKCS1v15(), hashes.SHA256())
    sv.text = base64.b64encode(signed).decode()
    return etree.tostring(a)


class HrisConnector(models.Model):
    _inherit = 'sapiones.hris.connector'

    # ---- kết nối ----
    sf_api_host = fields.Char(string='API server', help='Theo data center của khách, vd. api4.successfactors.com, '
                              'api2.sapsf.eu, apisalesdemo8.successfactors.com (môi trường demo của SAP).')
    sf_company_id = fields.Char(string='Company ID', help='Mã công ty (tenant) SuccessFactors — xem ở Hồ sơ người dùng › '
                                'Show version information, hoặc hỏi quản trị viên SuccessFactors.')
    sf_auth = fields.Selection([('oauth', 'OAuth 2.0 — SAML Bearer (khuyên dùng)'),
                                ('basic', 'Basic — tên + mật khẩu (chỉ khi tenant còn cho phép)')],
                               string='Xác thực SuccessFactors', default='oauth')
    sf_client_id = fields.Char(string='API Key (client_id)',
                               help='Khách đăng ký OAuth2 Client Application, dán chứng thư X.509 bên dưới vào đó, '
                                    'SuccessFactors cấp API Key.')
    sf_user_id = fields.Char(string='Người dùng kỹ thuật (user ID)',
                             help='User ID của tài khoản tích hợp có quyền API (Employee Central Import, OData API).')
    sf_use_username = fields.Boolean(string='Dùng username thay cho user ID', default=False)
    sf_private_key = fields.Text(string='Khoá riêng (PEM)', groups='base.group_system',
                                 help='Khoá RSA dùng ký SAML assertion. Bấm "Tạo cặp khoá" để sinh mới.')
    sf_certificate = fields.Text(string='Chứng thư X.509 (PEM)',
                                 help='Gửi chứng thư này cho quản trị viên SuccessFactors của khách để đăng ký '
                                      'OAuth2 Client Application.')
    sf_basic_user = fields.Char(string='Tên đăng nhập (Basic)', help='Dạng <username>@<company id>.')
    sf_basic_password = fields.Char(string='Mật khẩu (Basic)', groups='base.group_system')
    sf_token_url = fields.Char(string='Token endpoint (SuccessFactors)', compute='_compute_sf_urls')
    sf_odata_url = fields.Char(string='OData endpoint', compute='_compute_sf_urls')
    # ---- tuyển mới ----
    sf_id_mode = fields.Selection([('prefix', 'Tiền tố + mã ứng viên Sapiones'),
                                   ('onboard', 'Lấy từ trường nhận việc')],
                                  string='Cách sinh mã nhân viên', default='prefix',
                                  help='Dùng làm personIdExternal và userId. Nhiều khách đặt quy tắc sinh mã riêng — '
                                       'chọn "Lấy từ trường nhận việc" nếu HR cấp mã trước.')
    sf_id_prefix = fields.Char(string='Tiền tố mã', default='SAPI')
    sf_id_field = fields.Char(string='Mã trường chứa mã nhân viên')
    sf_upsert_user = fields.Boolean(string='Tạo User trước (bước tuỳ chọn)', default=False,
        help='Mặc định tắt: SAP khuyến cáo tạo PerPerson trước; bật nếu tenant của khách yêu cầu tạo User trước.')
    sf_event_reason = fields.Char(string='Lý do sự kiện (eventReason)', help='Mã picklist lý do tuyển mới, vd. HIRNEW.')
    sf_email_type = fields.Char(string='Loại email (mã picklist)', help='ID tuỳ chọn picklist "ecEmailType", vd. 8448.')
    sf_phone_type = fields.Char(string='Loại điện thoại (mã picklist)', help='ID tuỳ chọn picklist "ecPhoneType".')
    sf_country = fields.Char(string='Quốc gia (ISO 3 ký tự)', default='VNM')
    sf_phone_code = fields.Char(string='Mã vùng quốc tế', default='84')
    sf_field_birth_date = fields.Char(string='Mã trường ngày sinh (SF)', default='birth_date')
    sf_field_national_id = fields.Char(string='Mã trường số CCCD (SF)', default='national_id')
    sf_national_id_card_type = fields.Char(string='Loại giấy tờ (cardType)',
                                           help='Để trống = không gửi CCCD sang SuccessFactors.')

    @api.depends('sf_api_host')
    def _compute_sf_urls(self):
        for c in self:
            host = c._sf_host()
            c.sf_token_url = host and 'https://%s/oauth/token' % host
            c.sf_odata_url = host and 'https://%s/odata/v2/' % host

    def _sf_host(self):
        return re.sub(r'^https?://', '', (self.sf_api_host or '').strip()).strip('/')

    # ---------------------------------------------------------------- khoá
    def action_sf_generate_keys(self):
        """Sinh cặp khoá RSA 2048 + chứng thư tự ký 10 năm cho OAuth2 Client Application."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        self.ensure_one()
        if self.sudo().sf_private_key and not self.env.context.get('force_new_key'):
            raise UserError(_('Đã có khoá. Tạo khoá mới sẽ làm chứng thư đã đăng ký bên SuccessFactors hết hiệu lực — '
                              'xoá khoá cũ trước nếu thật sự muốn tạo lại.'))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Sapiones ATS - %s' % (self.company_id.name or '')),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'Sapiones')])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                .not_valid_after(now + timedelta(days=3650)).sign(key, hashes.SHA256()))
        self.sudo().write({
            'sf_private_key': key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption()).decode(),
            'sf_certificate': cert.public_bytes(serialization.Encoding.PEM).decode(),
        })
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'title': _('Đã tạo cặp khoá'),
            'message': _('Gửi "Chứng thư X.509" cho quản trị viên SuccessFactors để đăng ký OAuth2 Client Application, '
                         'rồi dán API Key họ cấp vào ô API Key.'), 'sticky': True}}

    # ---------------------------------------------------------------- xác thực
    def _sf_check(self):
        cfg = self.sudo()
        need = [(_('API server'), cfg.sf_api_host), (_('Company ID'), cfg.sf_company_id)]
        if cfg.sf_auth == 'oauth':
            need += [(_('API Key'), cfg.sf_client_id), (_('Người dùng kỹ thuật'), cfg.sf_user_id),
                     (_('Khoá riêng'), cfg.sf_private_key)]
        else:
            need += [(_('Tên đăng nhập'), cfg.sf_basic_user), (_('Mật khẩu'), cfg.sf_basic_password)]
        missing = [label for label, v in need if not v]
        if missing:
            raise UserError(_('Chưa cấu hình kết nối SuccessFactors: %s.') % ', '.join(missing))

    def _sf_auth_kwargs(self):
        cfg = self.sudo()
        if cfg.sf_auth == 'basic':
            return {'auth': (cfg.sf_basic_user, cfg.sf_basic_password)}
        cached = _TOKENS.get(self.id)
        if cached and cached[1] > time.time() + 60:
            return {'headers': {'Authorization': 'Bearer %s' % cached[0]}}
        assertion = build_saml_assertion(cfg.sf_private_key, cfg.sf_certificate, cfg.sf_client_id.strip(),
                                         cfg.sf_user_id.strip(), self.sf_token_url, use_username=cfg.sf_use_username)
        try:
            r = requests.post(self.sf_token_url, timeout=self.timeout or 30, data={
                'client_id': cfg.sf_client_id.strip(), 'company_id': cfg.sf_company_id.strip(),
                'grant_type': 'urn:ietf:params:oauth:grant-type:saml2-bearer',
                'assertion': base64.b64encode(assertion).decode()})
        except requests.RequestException as e:
            raise UserError(_('Không lấy được access token từ SuccessFactors: %s') % e)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400 or not data.get('access_token'):
            hint = ''
            low = r.text.lower()
            if 'signature' in low:
                hint = _(' — chứng thư đăng ký bên SuccessFactors không khớp khoá riêng của kết nối này.')
            elif 'client' in low or 'api key' in low:
                hint = _(' — kiểm tra API Key và Company ID.')
            raise UserError(_('SuccessFactors từ chối cấp access token (HTTP %(s)s): %(t)s%(h)s',
                              s=r.status_code, t=(data.get('error_description') or r.text)[:200], h=hint))
        _TOKENS[self.id] = (data['access_token'], time.time() + int(data.get('expires_in') or 3600))
        return {'headers': {'Authorization': 'Bearer %s' % data['access_token']}}

    def _sf_request(self, method, path, payload=None):
        self._sf_check()
        kw = self._sf_auth_kwargs()
        headers = dict(kw.pop('headers', {}), Accept='application/json')
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        url = self.sf_odata_url + path
        try:
            r = requests.request(method, url, headers=headers, timeout=self.timeout or 30,
                                 data=json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None,
                                 **kw)
        except requests.RequestException as e:
            raise UserError(_('Không kết nối được SuccessFactors: %s') % e)
        try:
            data = r.json()
        except ValueError:
            raise UserError(_('SuccessFactors trả nội dung không phải JSON (HTTP %(s)s): %(t)s',
                              s=r.status_code, t=r.text[:200]))
        if r.status_code >= 400:
            msg = ((data.get('error') or {}).get('message') or {})
            msg = msg.get('value') if isinstance(msg, dict) else msg
            hint = _(' — người dùng kỹ thuật chưa có quyền OData API / Employee Central Import.') \
                if r.status_code in (401, 403) else ''
            raise UserError(_('SuccessFactors báo lỗi HTTP %(s)s: %(m)s%(h)s', s=r.status_code,
                              m=(msg or r.text)[:250], h=hint))
        return data

    def _sf_upsert(self, entity, record):
        """Upsert 1 bản ghi; SuccessFactors trả 200 kể cả khi bản ghi lỗi → đọc status từng dòng."""
        body = dict(record, __metadata={'uri': entity})
        data = self._sf_request('POST', 'upsert?$format=json', body)
        for row in (data.get('d') or []):
            if (row.get('status') or '').upper() != 'OK':
                raise UserError(_('SuccessFactors từ chối %(e)s: %(m)s', e=entity,
                                  m=(row.get('message') or row.get('status') or '')[:250]))
        return data

    # ---------------------------------------------------------------- kiểm tra kết nối
    def _successfactors_test(self):
        data = self._sf_request('GET', 'FOCompany?$top=1&$select=externalCode,name&$format=json')
        rows = (data.get('d') or {}).get('results') or []
        msg = _('Kết nối SuccessFactors thành công (company %s).') % self.sf_company_id
        if rows:
            msg += _(' Đọc được pháp nhân %s.') % (rows[0].get('externalCode') or '')
        return msg

    # ---------------------------------------------------------------- tuyển mới
    def _sf_ids(self, c):
        if self.sf_id_mode == 'onboard':
            v = {x.code: x._plain() for x in c.sudo().onboard_value_ids}.get((self.sf_id_field or '').strip())
            return (v or '').strip() or None
        return '%s%06d' % ((self.sf_id_prefix or '').strip(), c.id)

    def _sf_records(self, c):
        """Danh sách (thực thể, bản ghi) theo đúng thứ tự upsert. Trường bổ sung từ bảng Ánh xạ trường."""
        src = self._source_values(c)
        onb = src['_onboard']
        pid = uid = self._sf_ids(c)
        start = sf_date(c.onboard_date)
        extra = {}
        for target, val in self._mapped(c):
            ent, _dot, fld = (target or '').partition('.')
            if fld:
                extra.setdefault(ent, {})[fld] = val
        recs = []
        if self.sf_upsert_user:
            recs.append(('User', {'userId': uid, 'username': uid, 'status': 'active', 'firstName': src['first_name'],
                                  'lastName': src['last_name'], 'email': c.email or None}))
        birth = sf_date(onb.get(self.sf_field_birth_date or ''))
        recs.append(('PerPerson', dict({'personIdExternal': pid}, **({'dateOfBirth': birth} if birth else {}))))
        recs.append(('EmpEmployment', {'personIdExternal': pid, 'userId': uid, 'startDate': start}))
        job = {'userId': uid, 'startDate': start, 'eventReason': self.sf_event_reason}
        for role, field in (('company', 'company'), ('business_unit', 'businessUnit'), ('division', 'division'),
                            ('department', 'department'), ('location', 'location'), ('cost_center', 'costCenter'),
                            ('job_profile', 'jobCode'), ('position', 'position'), ('pay_grade', 'payGrade'),
                            ('manager', 'managerId')):
            v = self._code(role, c)
            if v:
                job[field] = v
        if c.job_title or c.requisition_id.job_title:
            job['jobTitle'] = c.job_title or c.requisition_id.job_title
        recs.append(('EmpJob', job))
        recs.append(('PerPersonal', {'personIdExternal': pid, 'startDate': start,
                                     'firstName': src['first_name'], 'lastName': src['last_name']}))
        if c.email and self.sf_email_type:
            recs.append(('PerEmail', {'personIdExternal': pid, 'emailType': self.sf_email_type,
                                      'emailAddress': c.email.strip(), 'isPrimary': True}))
        if c.phone and self.sf_phone_type:
            recs.append(('PerPhone', {'personIdExternal': pid, 'phoneType': self.sf_phone_type,
                                      'countryCode': self.sf_phone_code or '84',
                                      'phoneNumber': re.sub(r'\D', '', c.phone).lstrip('0'), 'isPrimary': True}))
        nid = onb.get(self.sf_field_national_id or '')
        if nid and self.sf_national_id_card_type:
            recs.append(('PerNationalId', {'personIdExternal': pid, 'country': self.sf_country or 'VNM',
                                           'cardType': self.sf_national_id_card_type,
                                           'nationalId': re.sub(r'\s', '', nid), 'isPrimary': True}))
        out = []
        for ent, rec in recs:
            rec.update(extra.pop(ent, {}))
            out.append((ent, rec))
        for ent, rec in extra.items():               # thực thể khác do khách yêu cầu (vd. EmpCompensation)
            out.append((ent, rec))
        return out

    def _successfactors_missing(self, c):
        out = []
        if not self._sf_ids(c):
            out.append(_('chưa có mã nhân viên (trường "%s")') % (self.sf_id_field or ''))
        if not self.sf_event_reason:
            out.append(_('chưa cấu hình lý do sự kiện (eventReason)'))
        if not self._code('company', c):
            out.append(_('chưa có mã pháp nhân (Company) cho cửa hàng %s') % c.store_id.display_name)
        if not c.onboard_date:
            out.append(_('chưa có ngày nhận việc'))
        return out

    def _successfactors_preview(self, c):
        return '\n\n'.join('// %d. upsert %s\n%s' % (i + 1, ent, json.dumps(dict(rec, __metadata={'uri': ent}),
                                                                           ensure_ascii=False, indent=2))
                           for i, (ent, rec) in enumerate(self._sf_records(c)))

    def _successfactors_push(self, c):
        uid = None
        done = []
        for ent, rec in self._sf_records(c):
            try:
                self._sf_upsert(ent, rec)
            except UserError as e:
                raise UserError(_('%(e)s (đã xong: %(d)s — chạy lại sẽ upsert tiếp, không tạo trùng)',
                                  e=str(e), d=', '.join(done) or '—'))
            done.append(ent)
            uid = rec.get('userId') or uid
        return uid or self._sf_ids(c), _('SuccessFactors đã nhận: %s') % ', '.join(done)
