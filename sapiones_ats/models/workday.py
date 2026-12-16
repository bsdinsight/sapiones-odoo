# -*- coding: utf-8 -*-
"""Kết nối trực tiếp Workday qua Workday Web Services (SOAP) — dịch vụ Staffing, thao tác Hire_Employee.

Dựng theo tài liệu API công khai của Workday (Public Web Services API Directory, Staffing v45.0):
* Endpoint:  https://<máy chủ>/ccx/service/<tenant>/Staffing/<phiên bản>
* Xác thực:  (a) người dùng tích hợp ISU — WS-Security UsernameToken, tên đăng nhập dạng <user>@<tenant>
             (b) OAuth 2.0 — API Client for Integrations gắn với ISU: lấy access token rồi gửi Bearer
* Ghi:       Hire_Employee_Request → Hire_Employee_Event_Response (Employee_Reference / Event_Reference)
* Kiểm tra:  Get_Organizations (1 bản ghi) — chỉ đọc, dùng để thử xác thực + quyền + phiên bản API

Loại mã tham chiếu (Organization_Reference_ID, Location_ID, Job_Profile_ID...) và giá trị (lý do tuyển, loại nhân viên,
loại thời gian) do từng tenant đặt — tài liệu công khai không liệt kê — nên ĐỀU CẤU HÌNH ĐƯỢC; sai thì sửa cấu hình
sau lần thử đầu trên môi trường của khách, không cần sửa mã.
"""
import logging
import re

import requests
from lxml import etree

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

NS_SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
NS_WD = 'urn:com.workday/bsvc'
NS_WSSE = 'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd'
PW_TEXT = ('http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0'
           '#PasswordText')


def _wd(tag):
    return '{%s}%s' % (NS_WD, tag)


def _sub(parent, tag, text=None, **attrs):
    el = etree.SubElement(parent, _wd(tag), {_wd(k): v for k, v in attrs.items()})
    if text is not None:
        el.text = str(text)
    return el


def _ref(parent, tag, id_type, value):
    """<wd:X_Reference><wd:ID wd:type="...">value</wd:ID></wd:X_Reference> — bỏ qua nếu chưa cấu hình giá trị."""
    if not value:
        return None
    r = _sub(parent, tag)
    _sub(r, 'ID', value, type=id_type)
    return r


from .hris_connector import split_vn_name, parse_date  # noqa: E402


class HrisConnector(models.Model):
    _inherit = 'sapiones.hris.connector'

    # ---- kết nối ----
    wd_host = fields.Char(string='Máy chủ Workday', help='Phần tên máy trong địa chỉ Web Services của tenant, '
                          'vd. wd2-impl-services1.workday.com (sandbox) hoặc wd3-services1.myworkday.com.')
    wd_tenant = fields.Char(string='Tenant')
    wd_version = fields.Char(string='Phiên bản API', default='v45.0',
                             help='Phiên bản Workday Web Services, vd. v45.0. Phải là phiên bản tenant còn hỗ trợ.')
    wd_endpoint = fields.Char(string='Địa chỉ Staffing', compute='_compute_wd_endpoint')
    wd_auth = fields.Selection([('isu', 'Người dùng tích hợp (ISU) — tên + mật khẩu'),
                                ('oauth', 'OAuth 2.0 — API Client for Integrations')],
                               string='Xác thực Workday', default='isu')
    wd_username = fields.Char(string='Tên ISU', help='Không cần thêm @tenant — hệ thống tự ghép.')
    wd_password = fields.Char(string='Mật khẩu ISU', groups='base.group_system')
    wd_token_url = fields.Char(string='Token endpoint',
                               help='Để trống = https://<máy chủ>/ccx/oauth2/<tenant>/token')
    wd_client_id = fields.Char(string='Client ID')
    wd_client_secret = fields.Char(string='Client secret', groups='base.group_system')
    wd_refresh_token = fields.Char(string='Refresh token', groups='base.group_system',
                                   help='Workday cấp khi đăng ký API Client for Integrations. Để trống = dùng client credentials.')
    # ---- business process ----
    wd_auto_complete = fields.Boolean(string='Tự hoàn tất business process (Auto_Complete)', default=False,
        help='Tắt: hồ sơ tuyển mới đi theo luồng duyệt đã cấu hình trong Workday của khách.')
    wd_run_now = fields.Boolean(string='Chạy ngay (Run_Now)', default=True)
    wd_hire_reason = fields.Char(string='Lý do tuyển (Hire Reason)')
    wd_hire_reason_type = fields.Char(string='Loại mã lý do tuyển', default='General_Event_Subcategory_ID')
    wd_employee_type = fields.Char(string='Loại nhân viên (Employee Type)')
    wd_employee_type_type = fields.Char(string='Loại mã loại nhân viên', default='Employee_Type_ID')
    wd_time_full = fields.Char(string='Toàn thời gian → Time Type', default='Full_time')
    wd_time_part = fields.Char(string='Bán thời gian → Time Type', default='Part_time')
    wd_time_type_type = fields.Char(string='Loại mã Time Type', default='Position_Time_Type_ID')
    # ---- loại mã tham chiếu (theo tenant) ----
    wd_org_id_type = fields.Char(string='Loại mã Supervisory Organization', default='Organization_Reference_ID')
    wd_location_id_type = fields.Char(string='Loại mã Location', default='Location_ID')
    wd_job_profile_id_type = fields.Char(string='Loại mã Job Profile', default='Job_Profile_ID')
    wd_position_id_type = fields.Char(string='Loại mã Position', default='Position_ID')
    wd_country = fields.Char(string='Quốc gia (mã ISO 2 ký tự)', default='VN')
    wd_country_id_type = fields.Char(string='Loại mã quốc gia', default='ISO_3166-1_Alpha-2_Code')
    wd_usage_type = fields.Char(string='Loại liên hệ (Usage Type)', default='HOME')
    wd_usage_type_type = fields.Char(string='Loại mã Usage Type', default='Communication_Usage_Type_ID')
    wd_phone_code = fields.Char(string='Mã vùng quốc tế điện thoại', default='84')
    wd_phone_device = fields.Char(string='Loại thiết bị điện thoại', default='Mobile')
    wd_phone_device_type = fields.Char(string='Loại mã thiết bị điện thoại', default='Phone_Device_Type_ID')
    # ---- trường nhận việc → Workday ----
    wd_field_birth_date = fields.Char(string='Mã trường ngày sinh', default='birth_date')
    wd_field_national_id = fields.Char(string='Mã trường số CCCD', default='national_id')
    wd_national_id_type = fields.Char(string='Loại giấy tờ (National ID Type)',
                                      help='Để trống = không gửi số CCCD sang Workday.')
    wd_national_id_type_type = fields.Char(string='Loại mã National ID Type', default='National_ID_Type_Code')

    @api.depends('wd_host', 'wd_tenant', 'wd_version')
    def _compute_wd_endpoint(self):
        for c in self:
            c.wd_endpoint = c._wd_url('Staffing') if (c.wd_host and c.wd_tenant) else False

    # ---------------------------------------------------------------- giao tiếp
    def _wd_url(self, service):
        host = re.sub(r'^https?://', '', (self.wd_host or '').strip()).strip('/')
        return 'https://%s/ccx/service/%s/%s/%s' % (host, (self.wd_tenant or '').strip(), service,
                                                     (self.wd_version or 'v45.0').strip())

    def _wd_check(self):
        missing = [label for label, v in [(_('Máy chủ'), self.wd_host), (_('Tenant'), self.wd_tenant),
                                          (_('Phiên bản API'), self.wd_version)] if not v]
        cfg = self.sudo()
        if self.wd_auth == 'isu':
            missing += [label for label, v in [(_('Tên ISU'), cfg.wd_username), (_('Mật khẩu ISU'), cfg.wd_password)] if not v]
        else:
            missing += [label for label, v in [(_('Client ID'), cfg.wd_client_id), (_('Client secret'), cfg.wd_client_secret)] if not v]
        if missing:
            raise UserError(_('Chưa cấu hình kết nối Workday: %s.') % ', '.join(missing))

    def _wd_token(self):
        cfg = self.sudo()
        host = re.sub(r'^https?://', '', (cfg.wd_host or '').strip()).strip('/')
        url = cfg.wd_token_url or 'https://%s/ccx/oauth2/%s/token' % (host, cfg.wd_tenant.strip())
        data = ({'grant_type': 'refresh_token', 'refresh_token': cfg.wd_refresh_token} if cfg.wd_refresh_token
                else {'grant_type': 'client_credentials'})
        try:
            r = requests.post(url, data=data, auth=(cfg.wd_client_id, cfg.wd_client_secret),
                              timeout=cfg.timeout or 30)
        except requests.RequestException as e:
            raise UserError(_('Không lấy được access token từ Workday: %s') % e)
        if r.status_code >= 400:
            raise UserError(_('Workday từ chối cấp access token (%(s)s): %(t)s', s=r.status_code, t=r.text[:200]))
        token = (r.json() or {}).get('access_token')
        if not token:
            raise UserError(_('Workday không trả access token.'))
        return token

    def _wd_envelope(self, body_el):
        env = etree.Element('{%s}Envelope' % NS_SOAP, nsmap={'soapenv': NS_SOAP, 'wd': NS_WD})
        header = etree.SubElement(env, '{%s}Header' % NS_SOAP)
        if self.wd_auth == 'isu':
            cfg = self.sudo()
            sec = etree.SubElement(header, '{%s}Security' % NS_WSSE, nsmap={'wsse': NS_WSSE})
            tok = etree.SubElement(sec, '{%s}UsernameToken' % NS_WSSE)
            etree.SubElement(tok, '{%s}Username' % NS_WSSE).text = '%s@%s' % (cfg.wd_username.strip(), cfg.wd_tenant.strip())
            pw = etree.SubElement(tok, '{%s}Password' % NS_WSSE, Type=PW_TEXT)
            pw.text = cfg.wd_password
        body = etree.SubElement(env, '{%s}Body' % NS_SOAP)
        body.append(body_el)
        return etree.tostring(env, xml_declaration=True, encoding='UTF-8')

    def _wd_call(self, service, body_el):
        """Gửi 1 request SOAP; trả về phần tử đầu tiên trong Body của response. Lỗi → UserError dễ đọc."""
        self.ensure_one()
        self._wd_check()
        headers = {'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '""'}
        if self.wd_auth == 'oauth':
            headers['Authorization'] = 'Bearer %s' % self._wd_token()
        try:
            r = requests.post(self._wd_url(service), data=self._wd_envelope(body_el), headers=headers,
                              timeout=self.timeout or 30)
        except requests.RequestException as e:
            raise UserError(_('Không kết nối được Workday: %s') % e)
        try:
            root = etree.fromstring(r.content)
        except etree.XMLSyntaxError:
            raise UserError(_('Workday trả nội dung không phải SOAP (HTTP %(s)s): %(t)s',
                              s=r.status_code, t=r.text[:200]))
        fault = root.find('.//{%s}Fault' % NS_SOAP)
        if fault is not None:
            raise UserError(self._wd_fault_message(fault))
        if r.status_code >= 400:
            raise UserError(_('Workday trả lỗi HTTP %(s)s.', s=r.status_code))
        body = root.find('{%s}Body' % NS_SOAP)
        return body[0] if body is not None and len(body) else None

    @staticmethod
    def _wd_fault_message(fault):
        code = (fault.findtext('faultcode') or '').strip()
        text = (fault.findtext('faultstring') or '').strip()
        details = []
        for err in fault.iter(_wd('Validation_Error')):
            msg = err.findtext(_wd('Message')) or err.findtext(_wd('Detail_Message')) or ''
            xp = err.findtext(_wd('Xpath'))
            details.append(msg + (' [%s]' % xp if xp else ''))
        pf = fault.find('.//' + _wd('Processing_Fault'))
        if pf is not None and pf.findtext(_wd('Detail_Message')):
            details.append(pf.findtext(_wd('Detail_Message')))
        hint = ''
        if 'authentication' in (code + text).lower() or 'invalid username or password' in text.lower():
            hint = _(' — kiểm tra tên ISU / mật khẩu / tenant, và ISU đã được cấp quyền gọi Web Services chưa.')
        return _('Workday báo lỗi: %(t)s%(d)s%(h)s', t=text or code or 'SOAP Fault',
                 d=(' · ' + ' · '.join(d for d in details if d)) if details else '', h=hint)[:500]

    # ---------------------------------------------------------------- nút kiểm tra kết nối
    def _workday_test(self):
        """Gọi Get_Organizations lấy 1 bản ghi: kiểm tra địa chỉ, tenant, phiên bản API, xác thực và quyền đọc."""
        self.ensure_one()
        req = etree.Element(_wd('Get_Organizations_Request'), {_wd('version'): (self.wd_version or 'v45.0').strip()},
                            nsmap={'wd': NS_WD})
        rf = _sub(req, 'Response_Filter')
        _sub(rf, 'Page', 1)
        _sub(rf, 'Count', 1)
        rg = _sub(req, 'Response_Group')
        _sub(rg, 'Include_Roles_Data', 'false')
        _sub(rg, 'Include_Hierarchy_Data', 'false')
        res = self._wd_call('Staffing', req)
        total = res.findtext('.//' + _wd('Total_Results')) if res is not None else None
        msg = _('Kết nối Workday thành công (tenant %(t)s, %(v)s).', t=self.wd_tenant, v=self.wd_version)
        if total:
            msg += _(' ISU đọc được %s tổ chức.') % total
        return msg

    # ---------------------------------------------------------------- Hire_Employee
    def _wd_hire_request(self, c):
        """Dựng Hire_Employee_Request cho 1 ứng viên, đúng thứ tự phần tử theo XSD Staffing."""
        vals = {v.code: v._plain() for v in c.onboard_value_ids}
        req = etree.Element(_wd('Hire_Employee_Request'), {_wd('version'): (self.wd_version or 'v45.0').strip()},
                            nsmap={'wd': NS_WD})
        bp = _sub(req, 'Business_Process_Parameters')
        _sub(bp, 'Auto_Complete', 'true' if self.wd_auto_complete else 'false')
        _sub(bp, 'Run_Now', 'true' if self.wd_run_now else 'false')
        data = _sub(req, 'Hire_Employee_Data')

        # -- người mới (Applicant_Data → Personal_Data) --
        app = _sub(data, 'Applicant_Data')
        pd = _sub(app, 'Personal_Data')
        first, last = split_vn_name(vals.get('legal_name') or c.name)
        nd = _sub(_sub(_sub(pd, 'Name_Data'), 'Legal_Name_Data'), 'Name_Detail_Data')
        _ref(nd, 'Country_Reference', self.wd_country_id_type, self.wd_country)
        _sub(nd, 'First_Name', first)
        _sub(nd, 'Last_Name', last)
        birth = vals.get(self.wd_field_birth_date or '')
        if birth:
            iso = self._wd_date(birth)
            if iso:
                _sub(_sub(pd, 'Personal_Information_Data'), 'Birth_Date', iso)
        nid = vals.get(self.wd_field_national_id or '')
        if nid and self.wd_national_id_type:
            nd2 = _sub(_sub(_sub(pd, 'Identification_Data'), 'National_ID'), 'National_ID_Data')
            _sub(nd2, 'ID', re.sub(r'\D', '', nid))
            _ref(nd2, 'ID_Type_Reference', self.wd_national_id_type_type, self.wd_national_id_type)
            _ref(nd2, 'Country_Reference', self.wd_country_id_type, self.wd_country)
        if c.phone or c.email:
            cd = _sub(pd, 'Contact_Data')
            if c.phone:
                ph = _sub(cd, 'Phone_Data')
                _sub(ph, 'International_Phone_Code', self.wd_phone_code or '84')
                _sub(ph, 'Phone_Number', re.sub(r'\D', '', c.phone).lstrip('0'))
                _ref(ph, 'Phone_Device_Type_Reference', self.wd_phone_device_type, self.wd_phone_device)
                self._wd_usage(ph)
            if c.email:
                em = _sub(cd, 'Email_Address_Data')
                _sub(em, 'Email_Address', c.email.strip())
                self._wd_usage(em)

        # -- tổ chức / vị trí / ngày --
        req_ = c.requisition_id
        _ref(data, 'Organization_Reference', self.wd_org_id_type, self._code('org', c))
        _ref(data, 'Position_Reference', self.wd_position_id_type, self._code('position', c))
        _sub(data, 'Hire_Date', c.onboard_date.isoformat())
        ev = _sub(data, 'Hire_Employee_Event_Data')
        _ref(ev, 'Hire_Reason_Reference', self.wd_hire_reason_type, self.wd_hire_reason)
        _ref(ev, 'Employee_Type_Reference', self.wd_employee_type_type, self.wd_employee_type)
        pos = _sub(ev, 'Position_Details')
        _ref(pos, 'Job_Profile_Reference', self.wd_job_profile_id_type, self._code('job_profile', c))
        _sub(pos, 'Business_Title', c.job_title or req_.job_title or '')
        _ref(pos, 'Location_Reference', self.wd_location_id_type, self._code('location', c))
        _ref(pos, 'Position_Time_Type_Reference', self.wd_time_type_type,
             self.wd_time_part if c.employment_type == 'part_time' else self.wd_time_full)
        return req

    def _wd_usage(self, parent):
        u = _sub(parent, 'Usage_Data', Public='true')
        _ref(_sub(u, 'Type_Data', Primary='true'), 'Type_Reference', self.wd_usage_type_type, self.wd_usage_type or 'HOME')

    @staticmethod
    def _wd_date(text):
        d = parse_date(text)
        return d.isoformat() if d else None

    def _workday_missing(self, c):
        """Thiếu cấu hình ánh xạ cho ứng viên này → liệt kê để HR sửa trước khi gửi."""
        out = []
        if not self._code('org', c):
            out.append(_('cửa hàng %s chưa có mã Supervisory Organization') % c.store_id.display_name)
        if not (self._code('job_profile', c) or self._code('position', c)):
            out.append(_('yêu cầu tuyển dụng chưa có mã Job Profile / Position'))
        if not self.wd_hire_reason:
            out.append(_('chưa cấu hình lý do tuyển (Hire Reason)'))
        return out

    def _workday_preview(self, c):
        return etree.tostring(self._wd_hire_request(c), pretty_print=True, encoding='unicode')

    def _workday_push(self, c):
        """Gửi Hire_Employee. Trả về (mã nhân viên Workday hoặc tham chiếu sự kiện, ghi chú)."""
        res = self._wd_call('Staffing', self._wd_hire_request(c))
        if res is None:
            raise UserError(_('Workday không trả kết quả.'))

        def _id(tag, prefer):
            ref = res.find(_wd(tag))
            if ref is None:
                return None
            ids = {i.get(_wd('type')): i.text for i in ref.findall(_wd('ID'))}
            return ids.get(prefer) or next((v for v in ids.values() if v), None)

        emp = _id('Employee_Reference', 'Employee_ID')
        if emp:
            return emp, _('Workday đã tạo nhân viên')
        evt = _id('Event_Reference', 'WID')
        if evt:
            return 'EVENT:%s' % evt, _('Đã gửi — business process tuyển mới đang chờ hoàn tất / duyệt trong Workday')
        raise UserError(_('Workday không trả mã nhân viên hay mã sự kiện.'))


