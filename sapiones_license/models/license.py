import base64
import json
import logging
import urllib.error
import urllib.request
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields, models, _
from odoo.exceptions import UserError

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
except ImportError:
    Ed25519PublicKey = None

_logger = logging.getLogger(__name__)

# ── Bản cài riêng (on-premise): khoá ký Ed25519 ──────────────────────────────────
# Không mã: dùng chung ngưỡng miễn phí với SaaS (1 quản trị + 10 nhân viên tính phí — anh Đại
# chốt 14/12/2026). Có mã: giới hạn theo số nhân viên ghi trong mã, như trước.
DEFAULT_FREE_SEATS = 10           # chỉ còn dùng làm sàn cho mã cũ (seats < 10 nâng lên 10)
ONPREM_GRACE_DAYS = 30
PAYSLIP_LATE_DAY = 10             # phiếu lương tạo tới hết ngày này của tháng sau vẫn tính vào tháng kỳ lương            # ân hạn khi nâng cấp mà đang vượt ngưỡng mới (BA chốt 15/12/2026)
KEY_PREFIX = 'SAP1'
# Khóa công khai của BSD — chỉ BSD giữ khóa bí mật để phát hành license.
BSD_PUBLIC_KEY_HEX = '9a0e6005464b5f9194caad10088196b70edf83a6114151d06fbd0cfa209ff3a2'

# ── SaaS (sapiones.com): bảng giá 10/12/2026, trang Cây tài liệu 1498 ────────────
# Miễn phí 1 người quản trị + 10 người dùng (app, web hoặc cổng /my) + 10 ứng viên AI (một lần).
# Giá VND/tháng (tỷ giá cố định 26.500 đ/USD). Đổi giá bằng System Parameter, không sửa code.
SAAS_DEFAULTS = {
    'free_admin': 1,
    'free_mobile': 10,
    'free_ai': 10,
    'price_admin': 795000,
    'price_mobile': 79500,
    'price_ai': 53000,
}
BILLING_URL_DEFAULT = 'https://register.sapiones.com/v1/billing/sync'

# Người quản trị (tính phí quản trị) = người cấu hình hệ thống HOẶC xem dữ liệu nhân sự,
# lương, ứng viên TOÀN công ty (BA duyệt 14/12/2026, dac_ta_dem_nguoi_quan_tri.md).
# Nhóm của module chưa cài thì bỏ qua. Nhóm kéo theo (implied) cũng tính.
ADMIN_GROUP_XMLIDS = (
    'base.group_system',                              # Cài đặt
    'base.group_erp_manager',                         # Phân quyền
    'hr.group_hr_user',                               # Nhân sự: cán bộ (kéo theo bởi hr_manager, hr_director)
    'hr.group_hr_manager',
    'sapiones_hr_lifecycle.group_hr_director',
    'sapiones_benefit.group_benefit_manager',
    'sapiones_training_ehs_vn.group_training_manager',
    'sapiones_spend.group_spend_accountant',
    'sapiones_approval.group_approval_manager',       # cấu hình ma trận duyệt
    'sapiones_okr.group_okr_admin',                   # cấu hình kỳ OKR, xem OKR riêng tư toàn công ty
)
# Không tính quản trị: nhóm bị giới hạn theo đơn vị / cửa hàng (vd sapiones_ats.group_ats_sm —
# cửa hàng trưởng chỉ thấy ứng viên cửa hàng mình), nhóm xử lý việc (request_manager, project_board).

APP_LABELS = {
    'hr': 'Nhân sự & Tiền lương',
    'accounting': 'Kế toán',
    'einvoice': 'Hóa đơn điện tử',
    'sales': 'Kinh doanh',
    'hris': 'Kết nối HRIS (Workday, SuccessFactors, REST)',
}
# Quyền mua thêm ghi riêng trong mã ký, KHÔNG nằm trong apps='*' (anh Đại / BA chốt 15/12/2026).
EXTRA_FLAGS = ('project', 'hris', 'spend')


def _verify_token(key):
    """Trả về payload (dict) nếu chữ ký hợp lệ; None nếu không."""
    if not key or Ed25519PublicKey is None:
        return None
    try:
        parts = key.strip().split('.')
        if len(parts) != 3 or parts[0] != KEY_PREFIX:
            return None
        def _b64(s):
            return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
        payload_b, sig = _b64(parts[1]), _b64(parts[2])
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(BSD_PUBLIC_KEY_HEX))
        pub.verify(sig, payload_b)            # raises nếu sai chữ ký
        return json.loads(payload_b.decode('utf-8'))
    except Exception:
        return None


def _month_start(d):
    return d.replace(day=1)


class SapionesLicense(models.Model):
    _name = 'sapiones.license'
    _description = 'Bản quyền Sapiones'

    name = fields.Char(default='Bản quyền Sapiones')
    license_key = fields.Text(string='Mã bản quyền')
    customer_name = fields.Char(string='Khách hàng', compute='_compute_license', store=True)
    edition = fields.Selection([
        ('community', 'Cộng đồng (Miễn phí)'),
        ('pro', 'Professional'),
        ('enterprise', 'Enterprise'),
    ], string='Phiên bản', compute='_compute_license', store=True, default='community')
    max_employees = fields.Integer(string='Giới hạn nhân viên', compute='_compute_license',
        store=True, default=DEFAULT_FREE_SEATS)
    apps = fields.Char(string='App được cấp', compute='_compute_license', store=True, default='*')
    valid_until = fields.Date(string='Hiệu lực đến', compute='_compute_license', store=True)
    is_eval = fields.Boolean(string='Bản đánh giá', compute='_compute_license', store=True)
    project_licensed = fields.Boolean(string='Mã có gói Dự án', compute='_compute_license', store=True)
    hris_licensed = fields.Boolean(string='Mã có kết nối HRIS', compute='_compute_license', store=True)
    spend_licensed = fields.Boolean(string='Mã có gói Chi phí công tác', compute='_compute_license', store=True)
    state = fields.Selection([
        ('free', 'Miễn phí'),
        ('licensed', 'Đã kích hoạt'),
        ('eval', 'Đang đánh giá'),
        ('expired', 'Hết hiệu lực'),
        ('invalid', 'Khóa không hợp lệ'),
    ], string='Trạng thái', compute='_compute_license', store=True, default='free')
    employee_count = fields.Integer(string='NV đang hoạt động', compute='_compute_usage')
    seats_left = fields.Integer(string='Còn lại', compute='_compute_usage')
    over_cap = fields.Boolean(string='Vượt giới hạn', compute='_compute_usage')
    free_seats = fields.Integer(string='Hạn mức miễn phí', compute='_compute_usage')

    # ── SaaS ────────────────────────────────────────────────────────────────
    is_saas = fields.Boolean(string='Workspace SaaS', compute='_compute_saas')
    admin_count = fields.Integer(string='Người quản trị đang dùng', compute='_compute_saas')
    mobile_count = fields.Integer(string='Người dùng tháng này (app, web, cổng)', compute='_compute_saas')
    free_admin = fields.Integer(string='Quản trị miễn phí', compute='_compute_saas')
    free_mobile = fields.Integer(string='App miễn phí', compute='_compute_saas')
    allowed_admin = fields.Integer(string='Quản trị trong gói', compute='_compute_saas')
    allowed_mobile = fields.Integer(string='Người dùng trong gói', compute='_compute_saas')
    over_admin = fields.Integer(string='Quản trị dùng vượt', compute='_compute_saas')
    over_mobile = fields.Integer(string='Người dùng vượt gói', compute='_compute_saas')
    saas_state = fields.Selection([
        ('free', 'Miễn phí'),
        ('paid', 'Đang trong kỳ đã thanh toán'),
        ('over', 'Đang dùng vượt (tính vào kỳ sau)'),
        ('unpaid', 'Có bản kê chưa thanh toán'),
        ('locked', 'Khoá mềm: quá hạn thanh toán'),
    ], string='Tình trạng gói', compute='_compute_saas')
    saas_notice = fields.Char(string='Thông báo gói', compute='_compute_saas')

    # Ảnh chụp tình trạng thanh toán do máy chủ BSD trả về (cron đồng bộ hằng ngày).
    paid_admin = fields.Integer(string='Quản trị đã mua', readonly=True)
    paid_mobile = fields.Integer(string='Người dùng đã mua', readonly=True)
    period_start = fields.Date(string='Kỳ từ ngày', readonly=True)
    period_end = fields.Date(string='Kỳ đến ngày', readonly=True)
    due_ref = fields.Char(string='Bản kê chưa thanh toán', readonly=True)
    due_amount = fields.Integer(string='Số tiền cần thanh toán (đ)', readonly=True)
    due_date = fields.Date(string='Hạn thanh toán', readonly=True)
    due_url = fields.Char(string='Xem bản kê', readonly=True)
    billing_locked = fields.Boolean(string='Khoá mềm', readonly=True)
    billing_synced_at = fields.Datetime(string='Đồng bộ lần cuối', readonly=True)
    usage_ids = fields.One2many('sapiones.license.usage', 'license_id', string='Số dùng theo tháng')
    payslip_count = fields.Integer(string='Nhân viên có phiếu lương tháng này', compute='_compute_saas')
    use_only_count = fields.Integer(string='Nhân viên chỉ dùng app/web tháng này', compute='_compute_saas')
    project_user_count = fields.Integer(string='Người dùng Dự án tháng này', compute='_compute_saas')
    spend_user_count = fields.Integer(string='Người dùng Chi phí công tác tháng này', compute='_compute_saas')
    # Gói mua thêm và cấu hình do máy chủ BSD trả về khi đồng bộ.
    project_enabled = fields.Boolean(string='Đã mua gói Dự án', readonly=True)
    spend_enabled = fields.Boolean(string='Đã mua gói Chi phí công tác', readonly=True)
    billing_term = fields.Selection([('6', '6 tháng (trả 6 tháng)'), ('12', '1 năm (trả 10 tháng, tặng 2 tháng)')],
                                    string='Kỳ thanh toán', default='6', required=True,
                                    help='Áp dụng từ kỳ kế tiếp. Anh Đại chốt 16/12/2026: khách chọn 6 tháng hoặc 1 năm.')
    api_rate_per_key = fields.Integer(string='Giới hạn API mỗi khoá (lượt/phút)', readonly=True)
    api_rate_per_workspace = fields.Integer(string='Giới hạn API cả workspace (lượt/phút)', readonly=True)
    # Bản cài riêng: ân hạn khi ngưỡng miễn phí đổi từ 20 xuống 10 (đặt bởi migration 19.0.2.3.0).
    grace_until = fields.Date(string='Ân hạn bản miễn phí đến', compute='_compute_usage')

    # ------------------------------------------------------------------
    @api.model
    def _param(self, key, default=None):
        return self.env['ir.config_parameter'].sudo().get_param('sapiones_license.' + key, default)

    @api.model
    def _saas_num(self, key):
        try:
            return int(self._param(key, SAAS_DEFAULTS[key]))
        except (TypeError, ValueError):
            return SAAS_DEFAULTS[key]

    @api.model
    def _is_saas(self):
        return self._param('mode') == 'saas'

    @api.model
    def _free_seats(self):
        """Nhân viên miễn phí (bản cài riêng lẫn SaaS) — System Parameter
        'sapiones_license.free_mobile' (mặc định 10)."""
        return self._saas_num('free_mobile')

    # ── Đếm người dùng tính tiền ─────────────────────────────────────────
    @api.model
    def _not_billed_domain(self):
        """Tài khoản không bao giờ tính phí: hệ thống / bot và tài khoản hỗ trợ của BSD
        (danh sách login trong tham số support_logins, phân cách dấu phẩy)."""
        excluded = {SUPERUSER_ID}
        for xmlid in ('base.user_root', 'base.public_user', 'base.default_user'):
            rec = self.env.ref(xmlid, raise_if_not_found=False)
            if rec:
                excluded.add(rec.id)
        support = [s.strip().lower() for s in (self._param('support_logins') or '').split(',') if s.strip()]
        domain = [('active', '=', True), ('id', 'not in', list(excluded))]
        if support:
            domain.append(('login', 'not in', support))
        return domain

    @api.model
    def _admin_group_ids(self):
        ids = []
        for xmlid in ADMIN_GROUP_XMLIDS:
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                ids.append(grp.id)
        return ids

    @api.model
    def _billable_admin_domain(self):
        """Người quản trị: tài khoản nội bộ thuộc một nhóm trong ADMIN_GROUP_XMLIDS.
        Trưởng bộ phận, người xử lý yêu cầu… (nội bộ nhưng không thuộc nhóm) tính như người dùng."""
        return self._not_billed_domain() + [
            ('share', '=', False), ('all_group_ids', 'in', self._admin_group_ids())]

    @api.model
    def _count_admin(self):
        return self.env['res.users'].sudo().with_context(active_test=False).search_count(
            self._billable_admin_domain())

    @api.model
    def _billable_employee_domain(self, month):
        """Hook: hồ sơ nhân viên còn được tính phí trong tháng (dùng cho cả app lẫn cổng /my).
        Phân hệ khác thu hẹp thêm, vd. Nghỉ việc bỏ người ở chế độ "đã nghỉ" từ trước tháng."""
        return []

    @api.model
    def _billable_mobile_domain(self, month):
        """Nhân viên tính phí "dùng app" trong tháng. Hook: phân hệ khác thu hẹp thêm
        (vd. Nghỉ việc bỏ người ở chế độ "đã nghỉ")."""
        return [('sapiones_mobile_last_seen', '>=', fields.Datetime.to_datetime(month))] \
            + self._billable_employee_domain(month)

    @api.model
    def _billable_payslip_employee_ids(self, month):
        """Hook (Tính lương ghi đè): id nhân viên có phiếu lương tính vào tháng `month`."""
        return []

    @api.model
    def _count_people(self, month=None):
        """Nhân viên tính phí trong tháng, mỗi người MỘT lần (anh Đại chốt 15/12/2026):
        có phiếu lương HOẶC dùng app / web / cổng. Người quản trị không bị đếm lại.
        Trả {'payslip': số có phiếu lương, 'use_only': số chỉ dùng, không có phiếu lương}."""
        month = month or _month_start(fields.Date.context_today(self))
        users = self._people_using(month)
        admin_ids = set(self.env['res.users'].sudo().with_context(active_test=False)
                        .search(self._billable_admin_domain()).ids)
        Emp = self.env['hr.employee'].sudo().with_context(active_test=False)
        paid = set()
        for e in Emp.browse(self._billable_payslip_employee_ids(month)).read(['user_id']):
            uid = e['user_id'] and e['user_id'][0]
            if uid in admin_ids:
                continue
            paid.add(('u', uid) if uid else ('e', e['id']))
        return {'payslip': len(paid), 'use_only': len(users - paid)}

    @api.model
    def _count_mobile(self, month=None):
        """Tổng nhân viên tính phí trong tháng (có phiếu lương ∪ dùng app/web/cổng)."""
        c = self._count_people(month)
        return c['payslip'] + c['use_only']

    @api.model
    def _count_project_users(self, month=None):
        """Hook (Dự án ghi đè): số người thật sự dùng Dự án trong tháng."""
        return 0

    @api.model
    def _count_spend_users(self, month=None):
        """Hook (sapiones_spend ghi đè): số người dùng Chi phí công tác trong tháng."""
        return 0

    @api.model
    def _people_using(self, month=None):
        """Người dùng (giá thấp): mỗi người một lần trong tháng dù dùng app, web hay cổng /my.
        - nhân viên mở app trong tháng;
        - tài khoản nội bộ không quản trị, hoặc tài khoản cổng /my gắn với nhân viên đang làm,
          có mở Sapiones trong tháng (sapiones_last_seen chỉ ghi khi đủ điều kiện, xem
          ResUsers._sapiones_touch_web).
        Người quản trị không bị đếm lại ở đây."""
        month = month or _month_start(fields.Date.context_today(self))
        start = fields.Datetime.to_datetime(month)
        Users = self.env['res.users'].sudo().with_context(active_test=False)
        Emp = self.env['hr.employee'].sudo().with_context(active_test=False)
        admin_ids = set(Users.search(self._billable_admin_domain()).ids)
        people = set()
        for e in Emp.search_read(self._billable_mobile_domain(month), ['user_id']):
            uid = e['user_id'] and e['user_id'][0]
            if uid in admin_ids:
                continue
            people.add(('u', uid) if uid else ('e', e['id']))
        web = Users.search(self._not_billed_domain() + [
            ('sapiones_last_seen', '>=', start), ('id', 'not in', list(admin_ids))])
        portal = web.filtered('share')
        if portal:
            # Cổng /my: chỉ người gắn nhân viên còn tính phí (hook _billable_employee_domain).
            ok = Emp.search_read([('user_id', 'in', portal.ids)] + self._billable_employee_domain(month),
                                 ['user_id'])
            ok_ids = {e['user_id'][0] for e in ok}
            web = web.filtered(lambda u: not u.share or u.id in ok_ids)
        people.update(('u', uid) for uid in web.ids)
        return people

    @api.depends('license_key')
    def _compute_license(self):
        free = self._free_seats()
        for lic in self:
            payload = _verify_token(lic.license_key)
            if lic.license_key and payload is None:
                lic.update({'state': 'invalid', 'edition': 'community', 'max_employees': free,
                            'apps': '*', 'valid_until': False, 'is_eval': False, 'customer_name': False,
                            'project_licensed': False, 'hris_licensed': False,
                            'spend_licensed': False})
                continue
            if not payload:
                lic.update({'state': 'free', 'edition': 'community', 'max_employees': free,
                            'apps': '*', 'valid_until': False, 'is_eval': False, 'customer_name': False,
                            'project_licensed': False, 'hris_licensed': False,
                            'spend_licensed': False})
                continue
            exp_date = fields.Date.to_date(payload['exp']) if payload.get('exp') else False
            expired = bool(exp_date and exp_date < fields.Date.today())
            lic.customer_name = payload.get('cust')
            lic.max_employees = max(int(payload.get('seats', free)), free)
            lic.apps = payload.get('apps') or '*'
            lic.valid_until = exp_date
            lic.is_eval = bool(payload.get('eval'))
            lic.project_licensed = bool(payload.get('project'))
            lic.hris_licensed = bool(payload.get('hris'))
            lic.spend_licensed = bool(payload.get('spend'))
            lic.edition = payload.get('edition') or ('enterprise' if lic.max_employees > 100 else 'pro')
            lic.state = 'expired' if expired else ('eval' if lic.is_eval else 'licensed')

    @api.depends('max_employees', 'state')
    def _compute_usage(self):
        saas = self._is_saas()
        free = self._free_seats()
        grace = self._grace_until()
        active = self.env['hr.employee'].sudo().search_count([('active', '=', True)])
        billable = None if saas else self._count_mobile()
        for lic in self:
            licensed = lic.state in ('licensed', 'eval')
            # Có mã: đếm nhân viên đang làm như trước. Không mã: nhân viên tính phí trong tháng.
            count = active if (saas or licensed) else billable
            eff = lic._effective_seats()
            lic.employee_count = count
            lic.free_seats = free
            lic.grace_until = grace
            lic.seats_left = max(0, eff - count)
            lic.over_cap = count > eff and not saas

    @api.depends('paid_admin', 'paid_mobile', 'due_ref', 'billing_locked', 'period_end')
    def _compute_saas(self):
        saas = self._is_saas()
        admin, people = self._count_admin(), self._count_people()
        mobile = people['payslip'] + people['use_only']
        project_users = self._count_project_users()
        spend_users = self._count_spend_users()
        free_a, free_m = self._saas_num('free_admin'), self._saas_num('free_mobile')
        today = fields.Date.context_today(self)
        for lic in self:
            in_period = bool(lic.period_end and lic.period_end >= today)
            pa = lic.paid_admin if in_period else 0
            pm = lic.paid_mobile if in_period else 0
            lic.is_saas = saas
            lic.admin_count = admin
            lic.mobile_count = mobile
            lic.payslip_count = people['payslip']
            lic.use_only_count = people['use_only']
            lic.project_user_count = project_users
            lic.spend_user_count = spend_users
            lic.free_admin = free_a
            lic.free_mobile = free_m
            lic.allowed_admin = free_a + pa
            lic.allowed_mobile = free_m + pm
            lic.over_admin = max(0, admin - lic.allowed_admin)
            lic.over_mobile = max(0, mobile - lic.allowed_mobile)
            lic.saas_notice = lic._saas_notice_text(admin, mobile)
            if lic.billing_locked:
                lic.saas_state = 'locked'
            elif lic.due_ref:
                lic.saas_state = 'unpaid'
            elif lic.over_admin or lic.over_mobile:
                lic.saas_state = 'over'
            elif pa or pm:
                lic.saas_state = 'paid'
            else:
                lic.saas_state = 'free'

    def _saas_notice_text(self, admin, mobile):
        self.ensure_one()
        amount = '{:,}'.format(self.due_amount or 0).replace(',', '.')
        due = self.due_date.strftime('%d/%m/%Y') if self.due_date else ''
        if self.billing_locked:
            return _('Workspace đang khoá mềm vì bản kê %(r)s (%(a)s đ) quá hạn thanh toán. Bạn vẫn xem và '
                     'xuất được dữ liệu, chưa tạo mới được. Thanh toán xong bấm Đồng bộ ngay.',
                     r=self.due_ref or '', a=amount)
        if self.due_ref:
            return _('Bản kê %(r)s chưa thanh toán: %(a)s đ, hạn %(d)s. Quá hạn 14 ngày workspace sẽ bị khoá mềm.',
                     r=self.due_ref, a=amount, d=due)
        return _('Workspace đang dùng %(a)s người quản trị và %(m)s người dùng, vượt gói hiện có. Phần vượt '
                 'tính theo bảng giá vào bản kê kỳ sau, không bị chặn.', a=admin, m=mobile)

    @api.depends('name')
    def _compute_display_name(self):
        saas = self._is_saas()
        for lic in self:
            lic.display_name = _('Gói dịch vụ Sapiones') if saas else (lic.name or _('Bản quyền Sapiones'))

    # ------------------------------------------------------------------
    @api.model
    def _get(self):
        lic = self.sudo().search([], limit=1)
        return lic or self.sudo().create({})

    @api.model
    def _addon_unlocked(self, flag):
        """Gói mua thêm `flag` ('project' | 'spend') đang mở? SaaS: máy chủ BSD trả <flag>_enabled.
        Bản cài riêng: mã ký có cờ đó (không nằm trong apps='*'); mã cũ / không mã được ân hạn 30 ngày
        từ lúc nâng cấp (tham số <flag>_grace_until)."""
        lic = self._get()
        if self._is_saas():
            return bool(lic[flag + '_enabled'])
        if lic.state in ('licensed', 'eval') and lic[flag + '_licensed']:
            return True
        v = self._param(flag + '_grace_until')
        try:
            grace = fields.Date.to_date(v) if v else False
        except ValueError:
            grace = False
        return bool(grace and fields.Date.context_today(self) <= grace)

    @api.model
    def _spend_unlocked(self):
        """Gói Chi phí công tác (mua thêm, anh Đại chốt 16/12/2026)."""
        return self._addon_unlocked('spend')

    @api.model
    def _project_unlocked(self):
        """Gói Dự án (mua thêm) đang mở? SaaS: máy chủ BSD trả project_enabled. Bản cài riêng: mã ký
        có cờ 'project' (không nằm trong apps='*'); mã cũ / không mã được ân hạn 30 ngày từ lúc nâng
        cấp (tham số project_grace_until) — anh Đại chốt 15/12/2026."""
        return self._addon_unlocked('project')

    @api.model
    def _hris_unlocked(self):
        """Kết nối HRIS (Workday, SuccessFactors, REST HRIS). SaaS: mở khi workspace đang trong kỳ đã mua
        (gói trả phí). Bản cài riêng: mã ký có cờ 'hris'."""
        lic = self._get()
        if self._is_saas():
            today = fields.Date.context_today(self)
            return bool((lic.paid_admin or lic.paid_mobile) and lic.period_end and lic.period_end >= today)
        return lic.state in ('licensed', 'eval') and bool(lic.hris_licensed)

    @api.model
    def _grace_until(self):
        v = self._param('onprem_grace_until')
        try:
            return fields.Date.to_date(v) if v else False
        except ValueError:
            return False

    def _effective_seats(self):
        self.ensure_one()
        return self.max_employees if self.state in ('licensed', 'eval') else self._free_seats()

    def _entitled(self, app_code):
        self.ensure_one()
        if self.state not in ('licensed', 'eval'):
            return False
        apps = self.apps or '*'
        return apps == '*' or app_code in [a.strip() for a in apps.split(',')]

    def action_activate(self):
        self.ensure_one()
        self.invalidate_recordset(['state'])
        if self.license_key and self.state == 'invalid':
            raise UserError(_('Mã bản quyền không hợp lệ. Vui lòng kiểm tra lại hoặc liên hệ BSD.'))
        return True

    def action_sync_now(self):
        self.ensure_one()
        self._billing_sync(raise_error=True)
        return True

    @api.model
    def _raise_locked(self):
        lic = self._get()
        raise UserError(_(
            'Workspace đang bị khoá mềm vì bản kê %(r)s quá hạn thanh toán (hạn %(d)s).\n\n'
            'Bạn vẫn xem và xuất được dữ liệu, nhưng chưa tạo mới được. Thanh toán xong, '
            'hệ thống mở lại trong vòng vài phút (Cài đặt → Gói dịch vụ Sapiones → Đồng bộ ngay).',
            r=lic.due_ref or '', d=lic.due_date or ''))

    @api.model
    def check_app(self, app_code='hr'):
        """Gọi tại các action trả phí (tính lương, xuất lương, kê khai, tạo NV từ ứng viên).

        SaaS: chỉ chặn khi khoá mềm (quá hạn thanh toán). Dùng vượt gói thì KHÔNG chặn:
        phần vượt tính vào bản kê kỳ sau.
        Bản cài riêng: giữ cách cũ — đếm nhân viên, mở bằng khoá ký Ed25519."""
        if self.env.context.get('install_mode') or self.env.context.get('module'):
            return True
        if app_code == 'hris':
            if self._hris_unlocked():
                return True
            raise UserError(_(
                'Kết nối HRIS (Workday, SuccessFactors, REST) có trong gói trả phí của Sapiones. '
                'Liên hệ BSD để mua gói (Cài đặt → Gói dịch vụ / Bản quyền Sapiones).'))
        if self._is_saas():
            if self._get().billing_locked:
                self._raise_locked()
            return True
        lic = self._get()
        if lic.state in ('licensed', 'eval'):
            # Có mã hợp lệ: giữ nguyên cách cũ (đếm nhân viên đang làm, so với số trong mã).
            count = self.env['hr.employee'].sudo().search_count([('active', '=', True)])
            if lic._entitled(app_code) and count <= lic.max_employees:
                return True
        else:
            # Không mã: 1 quản trị + 10 nhân viên tính phí (có phiếu lương hoặc dùng) trong tháng.
            admin, count = self._count_admin(), self._count_mobile()
            free_a, free = self._saas_num('free_admin'), self._free_seats()
            if admin <= free_a and count <= free:
                return True
            grace = self._grace_until()
            if grace and fields.Date.context_today(self) <= grace:
                return True
            if lic.state != 'expired':
                raise UserError(_(
                    'Bản miễn phí dùng cho 1 người quản trị và %(f)s nhân viên (có phiếu lương hoặc dùng '
                    'app/web trong tháng). Tháng này doanh nghiệp có %(a)s người quản trị và %(n)s nhân viên.\n\n'
                    'Dữ liệu của bạn vẫn được giữ nguyên. Vui lòng kích hoạt bản quyền '
                    '(Cài đặt → Bản quyền Sapiones) để tiếp tục. Liên hệ BSD: https://bsdinsight.com',
                    f=free, a=admin, n=count))
        free = self._free_seats()
        app_name = APP_LABELS.get(app_code, app_code)
        if lic.state == 'expired':
            raise UserError(_(
                'Bản quyền "%(a)s" đã hết hiệu lực (%(d)s). Vui lòng gia hạn — liên hệ BSD.',
                a=app_name, d=lic.valid_until))
        raise UserError(_(
            'Doanh nghiệp đang có %(n)s nhân viên, vượt hạn mức miễn phí %(f)s NV cho "%(a)s".\n\n'
            'Dữ liệu của bạn vẫn được giữ nguyên. Vui lòng kích hoạt bản quyền '
            '(Cài đặt → Bản quyền Sapiones) để tiếp tục. Liên hệ BSD: https://bsdinsight.com',
            n=count, f=free, a=app_name))

    # ── Ghi số cao nhất theo tháng + thông báo khi vượt gói ──────────────
    @api.model
    def _track_usage(self, notify_user=None):
        """Cập nhật số cao nhất của tháng hiện tại. Gọi từ cron hằng ngày, khi tạo/bật
        người dùng nội bộ, và khi một người mở app / web / cổng lần đầu trong tháng."""
        if not self._is_saas():
            return
        lic = self._get()
        month = _month_start(fields.Date.context_today(self))
        row = self._track_month(lic, month)
        admin, mobile = row['admin'], row['mobile']
        before_over = row['before_over']
        lic.invalidate_recordset()
        after_over = admin > lic.allowed_admin or mobile > lic.allowed_mobile
        if notify_user and after_over and not before_over:
            notify_user._bus_send('simple_notification', {
                'type': 'warning', 'sticky': True,
                'title': _('Bắt đầu tính phí'),
                'message': _(
                    'Workspace có %(a)s người quản trị và %(m)s nhân viên tính phí trong tháng, '
                    'vượt gói hiện có (%(aa)s quản trị, %(mm)s nhân viên). Phần vượt được tính theo bảng giá '
                    'vào bản kê kỳ sau. Xem tại Cài đặt → Gói dịch vụ Sapiones.',
                    a=admin, m=mobile, aa=lic.allowed_admin, mm=lic.allowed_mobile),
            })

    @api.model
    def _track_month(self, lic, month, with_admin=True):
        """Ghi số cao nhất của một tháng. Nhân viên: tổng (có phiếu lương ∪ dùng) — khi tổng
        tăng thì ghi kèm phần tách. Người quản trị chỉ ghi cho tháng hiện tại (đếm theo nhóm lúc này)."""
        Usage = self.env['sapiones.license.usage'].sudo()
        row = Usage.search([('license_id', '=', lic.id), ('month', '=', month)], limit=1) \
            or Usage.create({'license_id': lic.id, 'month': month})
        admin = self._count_admin() if with_admin else row.admin_peak
        people = self._count_people(month)
        mobile = people['payslip'] + people['use_only']
        project = self._count_project_users(month)
        spend = self._count_spend_users(month)
        before_over = row.admin_peak > lic.allowed_admin or row.mobile_peak > lic.allowed_mobile
        vals = {'admin_peak': max(row.admin_peak, admin),
                'project_peak': max(row.project_peak, project),
                'spend_peak': max(row.spend_peak, spend)}
        if mobile > row.mobile_peak:
            vals.update(mobile_peak=mobile, payslip_peak=people['payslip'], use_only_peak=people['use_only'])
        row.write(vals)
        return {'admin': admin, 'mobile': mobile, 'before_over': before_over}

    @api.model
    def _cron_track_usage(self):
        self._track_usage()
        self._track_previous_month()

    @api.model
    def _track_previous_month(self):
        """Phiếu lương làm muộn: tới hết ngày 10 tháng sau vẫn tính vào tháng của kỳ lương
        (BA chốt 15/12/2026), nên tháng trước được đếm lại tới ngày 10."""
        if not self._is_saas():
            return
        today = fields.Date.context_today(self)
        if today.day > PAYSLIP_LATE_DAY:
            return
        prev = _month_start(_month_start(today) - timedelta(days=1))
        self._track_month(self._get(), prev, with_admin=False)

    # ── Đồng bộ với máy chủ BSD (register.sapiones.com) ─────────────────
    @api.model
    def _billing_payload(self):
        lic = self._get()
        Usage = self.env['sapiones.license.usage'].sudo()
        rows = Usage.search([('license_id', '=', lic.id)], order='month desc', limit=24)
        return {
            'tenant': self.env.cr.dbname,
            'token': self._param('tenant_token') or '',
            'term_months': int(lic.billing_term or 6),
            'counts': dict(admin=self._count_admin(), mobile=self._count_mobile(),
                           project=self._count_project_users(), spend=self._count_spend_users()),
            # mobile_peak = tổng nhân viên tính phí (khoá cũ, máy chủ bản cũ vẫn đọc được).
            'usage': [{'month': str(r.month), 'admin_peak': r.admin_peak, 'mobile_peak': r.mobile_peak,
                       'payslip_peak': r.payslip_peak, 'use_only_peak': r.use_only_peak,
                       'project_peak': r.project_peak, 'spend_peak': r.spend_peak}
                      for r in rows],
        }

    @api.model
    def _billing_apply(self, data):
        """Ghi ảnh chụp tình trạng thanh toán do máy chủ BSD trả về."""
        lic = self._get()
        vals = {
            'paid_admin': int(data.get('paid_admin') or 0),
            'paid_mobile': int(data.get('paid_mobile') or 0),
            'period_start': data.get('period_start') or False,
            'period_end': data.get('period_end') or False,
            'due_ref': data.get('due_ref') or False,
            'due_amount': int(data.get('due_amount') or 0),
            'due_date': data.get('due_date') or False,
            'due_url': data.get('due_url') or False,
            'billing_locked': bool(data.get('locked')),
            'project_enabled': bool(data.get('project_enabled')),
            'spend_enabled': bool(data.get('spend_enabled')),
            'api_rate_per_key': int(data.get('api_rate_per_key') or 0),
            'api_rate_per_workspace': int(data.get('api_rate_per_workspace') or 0),
            'billing_synced_at': fields.Datetime.now(),
        }
        lic.sudo().write(vals)
        return lic

    @api.model
    def _billing_sync(self, raise_error=False):
        if not self._is_saas():
            return False
        url = self._param('billing_url') or BILLING_URL_DEFAULT
        body = json.dumps(self._billing_payload()).encode()
        req = urllib.request.Request(url, data=body, method='POST',
                                     headers={'Content-Type': 'application/json',
                                              # Cloudflare chặn UA mặc định Python-urllib (lỗi 1010)
                                              'User-Agent': 'Sapiones-Workspace/19.0 (+https://sapiones.com)'})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode())
        except (urllib.error.URLError, ValueError, OSError) as e:
            # Lỗi mạng: giữ nguyên trạng thái cũ, không tự khoá hay mở.
            _logger.warning('Sapiones billing sync lỗi: %s', e)
            if raise_error:
                raise UserError(_('Chưa kết nối được máy chủ Sapiones, vui lòng thử lại sau.'))
            return False
        if not data.get('ok'):
            _logger.warning('Sapiones billing sync bị từ chối: %s', data.get('error'))
            if raise_error:
                raise UserError(_('Máy chủ Sapiones từ chối đồng bộ: %s') % (data.get('error') or ''))
            return False
        self._billing_apply(data)
        return True

    @api.model
    def _cron_billing_sync(self):
        self._track_usage()
        self._billing_sync()

    # ── Dải nhắc ở đầu màn hình (static/src/billing_banner.js) ─────────
    @api.model
    def get_banner(self):
        if not self._is_saas() or not self.env.user.has_group('base.group_system'):
            return False
        lic = self._get()
        if lic.billing_locked:
            return {'type': 'danger', 'text': _(
                'Workspace đang khoá mềm vì bản kê %(r)s quá hạn. Bạn vẫn xem và xuất được dữ liệu.',
                r=lic.due_ref or ''), 'url': lic.due_url or False}
        if lic.due_ref:
            return {'type': 'warning', 'text': _(
                'Bản kê %(r)s: %(a)s đ, hạn thanh toán %(d)s. Quá hạn 14 ngày workspace sẽ bị khoá mềm.',
                r=lic.due_ref, a='{:,}'.format(lic.due_amount).replace(',', '.'),
                d=lic.due_date.strftime('%d/%m/%Y') if lic.due_date else ''), 'url': lic.due_url or False}
        return False


class SapionesLicenseUsage(models.Model):
    _name = 'sapiones.license.usage'
    _description = 'Số người dùng cao nhất theo tháng'
    _order = 'month desc'

    license_id = fields.Many2one('sapiones.license', required=True, ondelete='cascade')
    month = fields.Date(string='Tháng', required=True)
    admin_peak = fields.Integer(string='Người quản trị (cao nhất)')
    mobile_peak = fields.Integer(string='Nhân viên tính phí (cao nhất)')
    payslip_peak = fields.Integer(string='— có phiếu lương')
    use_only_peak = fields.Integer(string='— chỉ dùng app/web')
    project_peak = fields.Integer(string='Người dùng Dự án (cao nhất)')
    spend_peak = fields.Integer(string='Người dùng Chi phí công tác (cao nhất)')

    _month_uniq = models.Constraint('unique(license_id, month)', 'Mỗi tháng một dòng.')


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    sapiones_mobile_last_seen = fields.Datetime(
        string='Lần dùng app gần nhất', readonly=True, copy=False, groups='hr.group_hr_user')

    def _sapiones_has_left(self):
        """Đã nghỉ việc: hồ sơ đã lưu trữ, hoặc ngày nghỉ việc ≤ hôm nay. Người đã nghỉ vẫn được
        mở app / cổng xem phiếu lương, văn bản (Lifecycle) nhưng KHÔNG tính phí (BA chốt 14/12/2026).
        Tháng nghỉ vẫn tính nếu đã dùng lúc còn làm."""
        self.ensure_one()
        if not self.active:
            return True
        dep = self['departure_date'] if 'departure_date' in self._fields else False
        return bool(dep and dep <= fields.Date.context_today(self))

    def _sapiones_touch_mobile(self):
        """Gọi khi app di động xác thực xong. Ghi tối đa mỗi giờ một lần; lần đầu trong
        tháng thì cập nhật số cao nhất của tháng (có thể bắt đầu tính phí).
        Người đã nghỉ việc: không ghi (_sapiones_has_left)."""
        now = fields.Datetime.now()
        for emp in self.sudo().with_context(active_test=False):
            if emp._sapiones_has_left():
                continue
            last = emp.sapiones_mobile_last_seen
            if last and now - last < timedelta(hours=1):
                continue
            first_in_month = not last or last < fields.Datetime.to_datetime(_month_start(now.date()))
            emp.sapiones_mobile_last_seen = now
            if first_in_month:
                self.env['sapiones.license'].sudo()._track_usage()

    @api.model_create_multi
    def create(self, vals_list):
        lic_model = self.env['sapiones.license']
        if lic_model._is_saas() and not self.env.context.get('install_mode') \
                and lic_model._get().billing_locked:
            lic_model._raise_locked()
        return super().create(vals_list)


class ResUsers(models.Model):
    _inherit = 'res.users'

    sapiones_last_seen = fields.Datetime(
        string='Lần mở Sapiones gần nhất (web, cổng)', readonly=True, copy=False,
        groups='base.group_system')

    def _sapiones_web_billable(self):
        """Lần mở web/cổng có được ghi để tính phí không. Nội bộ: luôn ghi. Cổng /my: chỉ khi
        gắn với nhân viên đang làm — ứng viên, khách, đối tác, người đã nghỉ không ghi
        (tháng nghỉ vẫn tính vì đã ghi lúc còn làm)."""
        self.ensure_one()
        if not self.share:
            return True
        emps = self.env['hr.employee'].sudo().search([('user_id', '=', self.id), ('active', '=', True)])
        return any(not e._sapiones_has_left() for e in emps)

    def _sapiones_touch_web(self):
        """Gọi khi người dùng đã đăng nhập mở một trang (ir.http). Ghi tối đa mỗi giờ một lần;
        lần đầu trong tháng thì cập nhật số cao nhất của tháng."""
        now = fields.Datetime.now()
        for user in self.sudo():
            last = user.sapiones_last_seen
            if last and now - last < timedelta(hours=1):
                continue
            if not user._sapiones_web_billable():
                continue
            first_in_month = not last or last < fields.Datetime.to_datetime(_month_start(now.date()))
            self.env.cr.execute('UPDATE res_users SET sapiones_last_seen = %s WHERE id = %s',
                                (now, user.id))
            user.invalidate_recordset(['sapiones_last_seen'])
            if first_in_month:
                self.env['sapiones.license'].sudo()._track_usage()

    @api.model_create_multi
    def create(self, vals_list):
        lic_model = self.env['sapiones.license']
        if lic_model._is_saas() and not self.env.context.get('install_mode') \
                and lic_model.sudo()._get().billing_locked:
            lic_model._raise_locked()
        users = super().create(vals_list)
        if lic_model._is_saas() and users.filtered(lambda u: not u.share):
            lic_model.sudo()._track_usage(notify_user=self.env.user)
        return users

    def write(self, vals):
        res = super().write(vals)
        if 'active' in vals or 'group_ids' in vals or 'groups_id' in vals:
            lic_model = self.env['sapiones.license']
            if lic_model._is_saas():
                lic_model.sudo()._track_usage(notify_user=self.env.user)
        return res
