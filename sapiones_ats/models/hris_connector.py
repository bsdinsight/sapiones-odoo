# -*- coding: utf-8 -*-
"""Kết nối hệ thống HR — danh mục, dùng chung cho mọi hãng.

Mỗi kết nối là một bản ghi; loại kết nối quyết định bộ nối (adapter):
* workday          — Workday Web Services / Staffing · Hire_Employee            (models/workday.py)
* successfactors   — SAP SuccessFactors Employee Central · OData v2 upsert       (models/successfactors.py)
* rest             — REST / Webhook JSON chung, có bảng ánh xạ trường → hợp với HRM trong nước có API
* file             — chưa kết nối API: chỉ dùng tệp xuất để nhập tay
* simulate         — mô phỏng cho demo, không gọi ra ngoài

Hai bảng dùng chung cho mọi loại:
* Ánh xạ mã  (sapiones.hris.code)      — mã bên hệ thống HR của cửa hàng / vùng / yêu cầu tuyển dụng, theo vai trò
                                         (tổ chức, địa điểm, Job Profile...). Tìm theo thứ tự: yêu cầu tuyển dụng →
                                         cửa hàng → vùng → mặc định của kết nối.
* Ánh xạ trường (sapiones.hris.field.map) — trường Sapiones → trường bên kia + quy tắc đổi giá trị.
"""
import json
import logging
import re
import secrets
from datetime import date, datetime

import requests

from odoo import api, fields, models, _
from odoo.exceptions import RedirectWarning, UserError

_logger = logging.getLogger(__name__)

KINDS = [
    ('workday', 'Workday'),
    ('successfactors', 'SAP SuccessFactors'),
    ('rest', 'REST / Webhook (JSON) — HRM khác có API'),
    ('file', 'Chưa kết nối API — xuất tệp nhập tay'),
    ('simulate', 'Mô phỏng (chỉ dùng cho demo)'),
]

# Loại kết nối gọi API ra ngoài: tính năng trả phí, mở bằng cờ 'hris' trong mã bản quyền hoặc gói SaaS đã mua.
# 'file' và 'simulate' không gọi ra ngoài nên dùng tự do.
PAID_KINDS = ('workday', 'successfactors', 'rest')
UPGRADE_URL = 'https://register.sapiones.com'

# Vai trò của mã ánh xạ. Mỗi bộ nối dùng một phần; REST dùng được tất cả (đưa vào payload "codes").
CODE_ROLES = [
    ('company', 'Pháp nhân / Company'),
    ('org', 'Tổ chức quản lý (Supervisory Org)'),
    ('business_unit', 'Business Unit'),
    ('division', 'Division'),
    ('department', 'Phòng ban / Department'),
    ('location', 'Địa điểm làm việc / Location'),
    ('cost_center', 'Trung tâm chi phí / Cost Center'),
    ('job_profile', 'Chức danh chuẩn / Job Profile — Job Code'),
    ('position', 'Vị trí định biên / Position'),
    ('pay_grade', 'Bậc lương / Pay Grade'),
    ('manager', 'Quản lý trực tiếp (mã nhân viên)'),
    ('other', 'Khác'),
]

SOURCES = [
    ('full_name', 'Họ tên'),
    ('first_name', 'Tên (gồm tên đệm)'),
    ('last_name', 'Họ'),
    ('email', 'Email'),
    ('phone', 'Điện thoại'),
    ('job_title', 'Vị trí ứng tuyển'),
    ('employment_type', 'Loại hình (full_time / part_time)'),
    ('onboard_date', 'Ngày nhận việc'),
    ('store_code', 'Mã cửa hàng'),
    ('store_name', 'Tên cửa hàng'),
    ('region_code', 'Mã vùng'),
    ('store_province', 'Cửa hàng — Tỉnh / TP'),
    ('store_ward', 'Cửa hàng — Phường / Xã'),
    ('store_address', 'Cửa hàng — địa chỉ đầy đủ'),
    ('home_province', 'Nơi ở ứng viên — Tỉnh / TP'),
    ('home_ward', 'Nơi ở ứng viên — Phường / Xã'),
    ('candidate_ref', 'Mã ứng viên trên Sapiones'),
    ('onboard', 'Trường nhận việc (theo mã trường)'),
    ('code', 'Mã ánh xạ (theo vai trò)'),
    ('constant', 'Giá trị cố định'),
]

TRANSFORMS = [
    ('none', 'Giữ nguyên'),
    ('date_iso', 'Ngày → YYYY-MM-DD'),
    ('date_dmy', 'Ngày → DD/MM/YYYY'),
    ('date_odata', 'Ngày → /Date(ms)/ (OData v2 — SuccessFactors)'),
    ('digits', 'Chỉ giữ chữ số'),
    ('phone_intl', 'Điện thoại → +84…'),
    ('upper', 'Chữ in hoa'),
    ('lower', 'Chữ thường'),
    ('value_map', 'Đổi giá trị theo bảng'),
]


def split_vn_name(full):
    """'Phan Thanh Viên' → ('Thanh Viên', 'Phan'): họ là từ đầu, tên + đệm là phần còn lại."""
    parts = (full or '').split()
    if len(parts) < 2:
        return (full or '').strip(), (full or '').strip()
    return ' '.join(parts[1:]), parts[0]


def parse_date(text):
    """'31/12/1999', '1999-12-31', date → date; không nhận ra → None."""
    if isinstance(text, (date, datetime)):
        return text if isinstance(text, date) and not isinstance(text, datetime) else text.date()
    m = re.match(r'^\s*(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\s*$', text or '')
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    m = re.match(r'^\s*(\d{4})-(\d{2})-(\d{2})', text or '')
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def set_path(obj, path, value):
    """set_path(d, 'employee.contact.email', v) — tạo dần các dict con."""
    keys = [k for k in (path or '').split('.') if k]
    if not keys:
        return
    cur = obj
    for k in keys[:-1]:
        nxt = cur.get(k)
        if not isinstance(nxt, dict):
            nxt = cur[k] = {}
        cur = nxt
    cur[keys[-1]] = value


class HrisConnector(models.Model):
    _name = 'sapiones.hris.connector'
    _description = 'Kết nối hệ thống HR'
    _order = 'company_id, sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Tên kết nối', required=True, help='vd. "Workday — Tập đoàn", "SuccessFactors — Công ty B".')
    kind = fields.Selection(KINDS, string='Loại hệ thống', required=True, default='rest')
    company_id = fields.Many2one('res.company', string='Công ty', required=True, default=lambda self: self.env.company,
                                 index=True)
    active = fields.Boolean(string='Đang dùng', default=True)
    timeout = fields.Integer(string='Thời gian chờ (giây)', default=30)
    last_test = fields.Char(string='Kiểm tra gần nhất', readonly=True)
    note = fields.Text(string='Ghi chú triển khai')
    code_ids = fields.One2many('sapiones.hris.code', 'connector_id', string='Ánh xạ mã')
    field_map_ids = fields.One2many('sapiones.hris.field.map', 'connector_id', string='Ánh xạ trường')
    code_count = fields.Integer(compute='_compute_counts', string='Số mã ánh xạ')
    synced_count = fields.Integer(compute='_compute_counts', string='Đã đồng bộ')

    # ---- REST / Webhook ----
    rest_url = fields.Char(string='URL nhận dữ liệu')
    rest_method = fields.Selection([('POST', 'POST'), ('PUT', 'PUT')], string='Phương thức', default='POST')
    rest_auth = fields.Selection([('none', 'Không'), ('bearer', 'Bearer token'), ('header', 'API key trong header'),
                                  ('basic', 'Basic (tên + mật khẩu)')], string='Xác thực', default='bearer')
    rest_header_name = fields.Char(string='Tên header API key', default='X-API-Key')
    rest_token = fields.Char(string='Token / API key', groups='base.group_system')
    rest_username = fields.Char(string='Tên đăng nhập')
    rest_password = fields.Char(string='Mật khẩu', groups='base.group_system')
    rest_id_path = fields.Char(string='Đường dẫn mã nhân viên trong phản hồi', default='id',
                               help='vd. "id", "data.employee_code". Phản hồi JSON đọc theo đường dẫn này.')
    rest_test_url = fields.Char(string='URL kiểm tra kết nối (GET)', help='Để trống = chỉ kiểm tra máy chủ trả lời.')

    # ---- trả phí + đồng ý gửi dữ liệu ra ngoài ----
    paid_locked = fields.Boolean(string='Cần nâng cấp', compute='_compute_paid_locked',
        help='Kết nối API sang Workday / SuccessFactors / REST là tính năng trả phí.')
    outbound_consent = fields.Boolean(string='Đồng ý gửi dữ liệu ra ngoài', copy=False,
        help='Bật nghĩa là công ty đồng ý gửi thông tin người mới (họ tên, liên hệ, vị trí, mã ánh xạ, các trường '
             'nhận việc đã ánh xạ) tới địa chỉ của hệ thống HR này. Tắt thì không gửi gì.')

    _name_company_uniq = models.Constraint('unique(name, company_id)', 'Tên kết nối đã có trong công ty này.')

    @api.model
    def _sapiones_hris_allowed(self):
        """Đã mở tính năng kết nối HRIS chưa. Quy tắc nằm ở sapiones_license._hris_unlocked (Billing):
        SaaS đang trong kỳ đã mua; bản cài riêng có mã ký mang cờ 'hris' (apps='*' KHÔNG tự mở)."""
        return bool(self.env['sapiones.license'].sudo()._hris_unlocked())

    @api.depends('kind')
    def _compute_paid_locked(self):
        allowed = self._sapiones_hris_allowed()
        for c in self:
            c.paid_locked = c.kind in PAID_KINDS and not allowed

    def _check_outbound(self):
        """Chặn mọi lời gọi ra ngoài khi chưa mở tính năng trả phí hoặc chưa đồng ý gửi dữ liệu."""
        self.ensure_one()
        if self.kind not in PAID_KINDS:
            return
        if not self._sapiones_hris_allowed():
            url = self.env['ir.config_parameter'].sudo().get_param('sapiones_ats.upgrade_url') or UPGRADE_URL
            raise RedirectWarning(
                _('Tính năng trả phí – Nâng cấp.\n\nKết nối API sang Workday, SAP SuccessFactors hoặc REST cần mã '
                  'bản quyền có quyền "Kết nối HRIS" hoặc gói Sapiones trả phí. Trong lúc chờ, bạn vẫn dùng được '
                  'loại "Chưa kết nối API — xuất tệp nhập tay".'),
                {'type': 'ir.actions.act_url', 'url': url, 'target': 'new'},
                _('Nâng cấp'))
        if not self.outbound_consent:
            raise UserError(_('Kết nối "%s" chưa bật "Đồng ý gửi dữ liệu ra ngoài" nên chưa gửi gì. '
                              'Bật ô này trên màn hình kết nối để bắt đầu.') % self.name)

    def _compute_counts(self):
        for c in self:
            c.code_count = len(c.code_ids)
            c.synced_count = self.env['sapiones.hris.sync.line'].sudo().search_count(
                [('job_id.connector_id', '=', c.id), ('state', '=', 'ok')])

    # ---------------------------------------------------------------- tra mã ánh xạ
    def _code(self, role, candidate=None, requisition=None, store=None):
        """Mã của vai trò `role`: ưu tiên yêu cầu tuyển dụng → cửa hàng → vùng → mặc định của kết nối."""
        self.ensure_one()
        requisition = requisition or (candidate and candidate.requisition_id)
        store = store or (candidate and candidate.store_id)
        codes = self.code_ids.filtered(lambda x: x.role == role)
        for dom in (lambda x: requisition and x.requisition_id == requisition,
                    lambda x: store and x.store_id == store and not x.requisition_id,
                    lambda x: store and x.region_id == store.region_id and not x.store_id and not x.requisition_id,
                    lambda x: not (x.requisition_id or x.store_id or x.region_id)):
            hit = codes.filtered(dom)
            if hit:
                return hit[0].code
        return False

    def _codes(self, candidate):
        return {r: self._code(r, candidate) for r, _l in CODE_ROLES if self._code(r, candidate)}

    # ---------------------------------------------------------------- giá trị nguồn chung
    def _source_values(self, c):
        vals = {v.code: v._plain() for v in c.onboard_value_ids}
        first, last = split_vn_name(vals.get('legal_name') or c.name)
        return {
            'full_name': c.name, 'first_name': first, 'last_name': last, 'email': c.email, 'phone': c.phone,
            'job_title': c.job_title or c.requisition_id.job_title, 'employment_type': c.employment_type,
            'onboard_date': c.onboard_date, 'store_code': c.store_id.code, 'store_name': c.store_id.name,
            'region_code': c.region_id.code, 'candidate_ref': c.id, '_onboard': vals,
            'store_province': c.store_id.state_id.name, 'store_ward': c.store_id.vn_ward_id.name,
            'store_address': c.store_id.address, 'home_province': c.home_state_id.name,
            'home_ward': c.home_ward_id.name,
        }

    def _mapped(self, c, targets_prefix=None):
        """Áp bảng ánh xạ trường → list (đích, giá trị). targets_prefix lọc theo tiền tố đích (vd. 'EmpJob.')."""
        src = self._source_values(c)
        out = []
        for m in self.field_map_ids.sorted('sequence'):
            if targets_prefix and not (m.target or '').startswith(targets_prefix):
                continue
            val = m._value(src, self, c)
            if val in (None, '', False) and not m.send_empty:
                continue
            out.append((m.target, val))
        return out

    # ---------------------------------------------------------------- điểm vào cho đồng bộ
    def _missing(self, c):
        """Danh sách thiếu sót cấu hình / ánh xạ khiến không gửi được ứng viên này (rỗng = đủ)."""
        self.ensure_one()
        fn = getattr(self, '_%s_missing' % self.kind, None)
        return fn(c) if fn else []

    def _push(self, c):
        """Gửi 1 người mới sang hệ thống HR. Trả về (mã bên kia, ghi chú). Lỗi → UserError."""
        self.ensure_one()
        self._check_outbound()
        missing = self._missing(c)
        if missing:
            raise UserError(_('Chưa đủ ánh xạ cho %(k)s: %(m)s.', k=self.name, m='; '.join(missing)))
        fn = getattr(self, '_%s_push' % self.kind, None)
        if not fn:
            raise UserError(_('Kết nối "%s" chưa có API — dùng "Xuất tệp" để nhập tay.') % self.name)
        return fn(c)

    def action_test(self):
        self.ensure_one()
        self._check_outbound()
        fn = getattr(self, '_%s_test' % self.kind, None)
        if not fn:
            raise UserError(_('Loại kết nối này không có bước kiểm tra.'))
        try:
            msg = fn()
        except UserError as e:
            self.sudo().last_test = _('%(t)s — LỖI: %(e)s', t=fields.Datetime.now(), e=str(e)[:200])
            raise
        self.sudo().last_test = '%s — %s' % (fields.Datetime.now(), msg)
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'title': _('Kiểm tra kết nối'), 'message': msg, 'sticky': False}}

    def action_open_codes(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Ánh xạ mã — %s') % self.name,
                'res_model': 'sapiones.hris.code', 'view_mode': 'list',
                'domain': [('connector_id', '=', self.id)], 'context': {'default_connector_id': self.id}}

    # ---------------------------------------------------------------- simulate / file
    def _simulate_push(self, c):
        return c.external_hris_id or 'SIM-%s' % secrets.token_hex(3).upper(), _('Mô phỏng — không gọi ra ngoài')

    def _simulate_test(self):
        return _('Kết nối mô phỏng luôn sẵn sàng (không gọi ra ngoài).')

    # ---------------------------------------------------------------- REST / Webhook
    def _rest_headers(self):
        cfg = self.sudo()
        h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if cfg.rest_auth == 'bearer' and cfg.rest_token:
            h['Authorization'] = 'Bearer %s' % cfg.rest_token
        elif cfg.rest_auth == 'header' and cfg.rest_token:
            h[cfg.rest_header_name or 'X-API-Key'] = cfg.rest_token
        return h

    def _rest_auth(self):
        cfg = self.sudo()
        return (cfg.rest_username or '', cfg.rest_password or '') if cfg.rest_auth == 'basic' else None

    def _rest_payload(self, c):
        """Có bảng ánh xạ trường → dựng JSON theo đúng bảng. Chưa có → gói chuẩn của Sapiones."""
        if self.field_map_ids:
            body = {}
            for target, val in self._mapped(c):
                set_path(body, target, val)
            return body
        src = self._source_values(c)
        return {
            'source': 'sapiones', 'candidate_ref': c.id, 'external_id': c.external_hris_id or None,
            'full_name': src['full_name'], 'first_name': src['first_name'], 'last_name': src['last_name'],
            'email': c.email, 'phone': c.phone, 'position': src['job_title'], 'employment_type': c.employment_type,
            'store_code': c.store_id.code, 'region_code': c.region_id.code,
            'onboard_date': c.onboard_date and c.onboard_date.isoformat(),
            'codes': self._codes(c), 'fields': src['_onboard'],
        }

    def _rest_missing(self, c):
        return [] if self.rest_url else [_('chưa có URL nhận dữ liệu')]

    def _rest_push(self, c):
        try:
            r = requests.request(self.rest_method or 'POST', self.rest_url,
                                 data=json.dumps(self._rest_payload(c), ensure_ascii=False, default=str).encode(),
                                 headers=self._rest_headers(), auth=self._rest_auth(), timeout=self.timeout or 30)
        except requests.RequestException as e:
            raise UserError(_('Không kết nối được %(n)s: %(e)s', n=self.name, e=e))
        if r.status_code >= 400:
            raise UserError(_('%(n)s trả lỗi %(s)s: %(t)s', n=self.name, s=r.status_code, t=r.text[:200]))
        try:
            data = r.json()
        except ValueError:
            raise UserError(_('%s trả về nội dung không phải JSON.') % self.name)
        ext = data
        for k in (self.rest_id_path or 'id').split('.'):
            ext = ext.get(k) if isinstance(ext, dict) else None
        if ext in (None, ''):
            raise UserError(_('%(n)s không trả mã nhân viên ở "%(p)s".', n=self.name, p=self.rest_id_path or 'id'))
        return str(ext), _('Đã gửi sang %s') % self.name

    def _rest_test(self):
        url = self.rest_test_url or self.rest_url
        if not url:
            raise UserError(_('Chưa có URL.'))
        try:
            r = requests.get(url, headers=self._rest_headers(), auth=self._rest_auth(), timeout=self.timeout or 30)
        except requests.RequestException as e:
            raise UserError(_('Không kết nối được: %s') % e)
        if r.status_code in (401, 403):
            raise UserError(_('Máy chủ từ chối xác thực (HTTP %s) — kiểm tra token / tài khoản.') % r.status_code)
        if not self.rest_test_url:
            return _('Máy chủ trả lời (HTTP %s).') % r.status_code
        if r.status_code >= 400:
            raise UserError(_('URL kiểm tra trả lỗi HTTP %s.') % r.status_code)
        return _('Kết nối thành công (HTTP %s).') % r.status_code

    def action_preview_payload(self):
        """Xem trước nội dung sẽ gửi cho 1 ứng viên đang chờ nhận việc — để đối chiếu với bên HR của khách."""
        self.ensure_one()
        c = self.env['sapiones.candidate'].sudo().search([('ats_status', '=', 'wait_onboard')], limit=1) \
            or self.env['sapiones.candidate'].sudo().search([], limit=1)
        if not c:
            raise UserError(_('Chưa có ứng viên nào để xem trước.'))
        fn = getattr(self, '_%s_preview' % self.kind, None)
        text = fn(c) if fn else json.dumps(self._rest_payload(c), ensure_ascii=False, indent=2, default=str)
        missing = self._missing(c)
        wiz = self.env['sapiones.hris.preview'].create({
            'connector_id': self.id, 'candidate_id': c.id, 'content': text,
            'missing': '\n'.join('• %s' % m for m in missing) or False})
        return {'type': 'ir.actions.act_window', 'res_model': wiz._name, 'res_id': wiz.id, 'view_mode': 'form',
                'target': 'new', 'name': _('Xem trước nội dung gửi')}


class HrisPreview(models.TransientModel):
    _name = 'sapiones.hris.preview'
    _description = 'Xem trước nội dung gửi hệ thống HR'

    connector_id = fields.Many2one('sapiones.hris.connector', readonly=True)
    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên mẫu', readonly=True)
    content = fields.Text(string='Nội dung', readonly=True)
    missing = fields.Text(string='Còn thiếu', readonly=True)


class HrisCode(models.Model):
    """Mã bên hệ thống HR của một đối tượng Sapiones, theo vai trò. Để trống cả yêu cầu / cửa hàng / vùng = mặc định."""
    _name = 'sapiones.hris.code'
    _description = 'Ánh xạ mã sang hệ thống HR'
    _order = 'connector_id, role, region_id, store_id, requisition_id'

    connector_id = fields.Many2one('sapiones.hris.connector', string='Kết nối', required=True, ondelete='cascade',
                                   index=True)
    kind = fields.Selection(related='connector_id.kind')
    role = fields.Selection(CODE_ROLES, string='Vai trò mã', required=True)
    region_id = fields.Many2one('sapiones.store.region', string='Vùng', ondelete='cascade', index=True)
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng', ondelete='cascade', index=True)
    requisition_id = fields.Many2one('sapiones.recruitment.requisition', string='Yêu cầu tuyển dụng',
                                     ondelete='cascade', index=True)
    code = fields.Char(string='Mã bên hệ thống HR', required=True)
    scope = fields.Char(string='Áp cho', compute='_compute_scope')

    _uniq = models.Constraint('unique(connector_id, role, region_id, store_id, requisition_id)',
                              'Đã có mã cho vai trò này ở cùng phạm vi.')

    @api.depends('region_id', 'store_id', 'requisition_id')
    def _compute_scope(self):
        for r in self:
            r.scope = (r.requisition_id and _('Yêu cầu: %s') % r.requisition_id.display_name) or \
                      (r.store_id and _('Cửa hàng: %s') % r.store_id.display_name) or \
                      (r.region_id and _('Vùng: %s') % r.region_id.display_name) or _('Mặc định (mọi nơi)')


class HrisFieldMap(models.Model):
    _name = 'sapiones.hris.field.map'
    _description = 'Ánh xạ trường sang hệ thống HR'
    _order = 'connector_id, sequence, id'

    connector_id = fields.Many2one('sapiones.hris.connector', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    target = fields.Char(string='Trường đích', required=True,
                         help='REST: đường dẫn trong JSON, vd. "employee.firstName". '
                              'SuccessFactors: Thực thể.trường, vd. "EmpJob.customString1", "PerPersonal.nationality".')
    source = fields.Selection(SOURCES, string='Lấy từ', required=True, default='full_name')
    source_key = fields.Char(string='Mã trường / vai trò',
                             help='Với "Trường nhận việc": mã trường (Cấu hình › Trường thông tin nhận việc). '
                                  'Với "Mã ánh xạ": vai trò, vd. location, department.')
    constant = fields.Char(string='Giá trị cố định')
    transform = fields.Selection(TRANSFORMS, string='Đổi giá trị', default='none', required=True)
    value_map = fields.Text(string='Bảng đổi giá trị', help='Mỗi dòng: giá_trị_Sapiones=giá_trị_bên_kia, '
                                                            'vd.\nfull_time=FT\npart_time=PT')
    send_empty = fields.Boolean(string='Gửi cả khi rỗng', default=False)

    def _value(self, src, connector, c):
        if self.source == 'constant':
            val = self.constant
        elif self.source == 'onboard':
            val = src['_onboard'].get((self.source_key or '').strip())
        elif self.source == 'code':
            val = connector._code((self.source_key or '').strip(), c)
        else:
            val = src.get(self.source)
        return self._apply(val)

    def _apply(self, val):
        t = self.transform
        if t in ('date_iso', 'date_dmy', 'date_odata') or isinstance(val, (date, datetime)):
            d = parse_date(val)
            if not d:
                return val
            if t == 'date_odata':
                from .successfactors import sf_date
                return sf_date(d)
            return d.strftime('%d/%m/%Y') if t == 'date_dmy' else d.isoformat()
        if val in (None, False):
            return val
        val = str(val)
        if t == 'digits':
            return re.sub(r'\D', '', val)
        if t == 'phone_intl':
            d = re.sub(r'\D', '', val)
            if d.startswith('84'):
                return '+' + d
            return '+84' + (d[1:] if d.startswith('0') else d)
        if t == 'upper':
            return val.upper()
        if t == 'lower':
            return val.lower()
        if t == 'value_map':
            table = dict(l.split('=', 1) for l in (self.value_map or '').splitlines() if '=' in l)
            table = {k.strip(): v.strip() for k, v in table.items()}
            return table.get(val.strip(), val)
        return val


class Store(models.Model):
    _inherit = 'sapiones.store'

    hris_code_ids = fields.One2many('sapiones.hris.code', 'store_id', string='Mã trên hệ thống HR')


class StoreRegion(models.Model):
    _inherit = 'sapiones.store.region'

    hris_code_ids = fields.One2many('sapiones.hris.code', 'region_id', string='Mã trên hệ thống HR')


class Requisition(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    hris_code_ids = fields.One2many('sapiones.hris.code', 'requisition_id', string='Mã trên hệ thống HR')
