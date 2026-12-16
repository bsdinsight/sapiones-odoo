# -*- coding: utf-8 -*-
"""Vùng → Cửa hàng (BRD mục 3): phạm vi dữ liệu của HR (theo vùng) và cửa hàng trưởng (theo cửa hàng)."""
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError


class StoreRegion(models.Model):
    _name = 'sapiones.store.region'
    _description = 'Vùng'
    _order = 'sequence, name'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Tên vùng', required=True)
    code = fields.Char(string='Mã vùng', required=True)
    store_ids = fields.One2many('sapiones.store', 'region_id', string='Cửa hàng')
    store_count = fields.Integer(compute='_compute_store_count', string='Số cửa hàng')
    active = fields.Boolean(string='Đang dùng', default=True)

    _code_uniq = models.Constraint('unique(code)', 'Mã vùng đã tồn tại.')

    def _compute_store_count(self):
        for r in self:
            r.store_count = len(r.store_ids)


class Store(models.Model):
    _name = 'sapiones.store'
    _description = 'Cửa hàng / điểm làm việc'
    _order = 'region_id, name'
    _inherit = ['mail.thread']

    name = fields.Char(string='Tên cửa hàng', required=True, tracking=True)
    code = fields.Char(string='Mã cửa hàng', required=True, tracking=True)
    region_id = fields.Many2one('sapiones.store.region', string='Vùng', required=True, tracking=True, index=True)
    address = fields.Char(string='Địa chỉ')
    manager_ids = fields.Many2many('res.users', 'sapiones_store_manager_rel', 'store_id', 'user_id',
                                   string='Cửa hàng trưởng', tracking=True)
    active = fields.Boolean(string='Đang dùng', default=True)

    _code_uniq = models.Constraint('unique(code)', 'Mã cửa hàng đã tồn tại.')

    @api.depends('name', 'code')
    def _compute_display_name(self):
        for s in self:
            s.display_name = '%s - %s' % (s.code, s.name) if s.code else s.name


class ResUsers(models.Model):
    _inherit = 'res.users'

    ats_region_ids = fields.Many2many('sapiones.store.region', 'sapiones_user_region_rel', 'user_id', 'region_id',
                                      string='Vùng phụ trách (HR)',
                                      help='HR chỉ thấy ứng viên thuộc các vùng này. Để trống = toàn hệ thống.')
    ats_store_ids = fields.Many2many('sapiones.store', 'sapiones_store_manager_rel', 'user_id', 'store_id',
                                     string='Cửa hàng quản lý')
    ats_role = fields.Selection([('hr', 'HR'), ('sm', 'Cửa hàng trưởng'), ('both', 'HR + Cửa hàng trưởng'),
                                 ('none', '—')], string='Vai trò tuyển dụng', compute='_compute_ats_role')
    ats_days_inactive = fields.Integer(string='Số ngày chưa đăng nhập', compute='_compute_ats_days_inactive')

    def _compute_ats_role(self):
        for u in self:
            is_sm, is_hr = u.has_group('sapiones_ats.group_ats_sm'), u.has_group('hr.group_hr_user')
            u.ats_role = 'both' if is_sm and is_hr else 'hr' if is_hr else 'sm' if is_sm else 'none'

    def _compute_ats_days_inactive(self):
        now = fields.Datetime.now()
        for u in self:
            ref = u.login_date or u.create_date
            u.ats_days_inactive = (now - ref).days if ref else 0

    # -------- quản lý tài khoản bởi HR (không cần quyền quản trị hệ thống) --------
    def _ats_check_manager(self):
        if not self.env.user.has_group('hr.group_hr_manager'):
            raise AccessError(_('Chỉ Quản lý nhân sự mới quản lý tài khoản tuyển dụng.'))
        protected = self.filtered(lambda u: u.has_group('base.group_system') or u.id == self.env.user.id)
        if protected:
            raise UserError(_('Không thao tác được trên tài khoản quản trị hệ thống hoặc chính bạn: %s')
                            % ', '.join(protected.mapped('name')))

    def action_ats_lock(self):
        self._ats_check_manager()
        for u in self:
            u.sudo().active = False
            self.env['sapiones.ats.audit']._log('user', u, 'Đang hoạt động', 'Đã khoá')
        return True

    def action_ats_unlock(self):
        self._ats_check_manager()
        for u in self:
            u.sudo().active = True
            self.env['sapiones.ats.audit']._log('user', u, 'Đã khoá', 'Đang hoạt động')
        return True

    def action_ats_reset_password(self):
        self._ats_check_manager()
        self.sudo().action_reset_password()
        for u in self:
            self.env['sapiones.ats.audit']._log('user', u, note=_('Gửi email đặt lại mật khẩu'))
        return True

    def action_ats_edit_scope(self):
        self.ensure_one()
        self._ats_check_manager()
        return {
            'type': 'ir.actions.act_window', 'name': _('Phạm vi tuyển dụng'), 'res_model': 'sapiones.ats.user.wizard',
            'view_mode': 'form', 'target': 'new',
            'context': {'default_user_id': self.id, 'default_name': self.name, 'default_email': self.login,
                        'default_role': self.ats_role if self.ats_role != 'none' else 'sm',
                        'default_store_ids': self.ats_store_ids.ids, 'default_region_ids': self.ats_region_ids.ids},
        }


class AtsAudit(models.Model):
    """Nhật ký kiểm tra (NFR): ai, khi nào, giá trị cũ, giá trị mới.
    Đổi trạng thái ứng viên ghi riêng ở "Nhật ký trạng thái"; mọi thao tác khác ghi ở đây."""
    _name = 'sapiones.ats.audit'
    _description = 'Nhật ký kiểm tra tuyển dụng'
    _order = 'create_date desc, id desc'

    create_date = fields.Datetime(string='Thời điểm', readonly=True)
    user_id = fields.Many2one('res.users', string='Người thực hiện', readonly=True, default=lambda self: self.env.user)
    action = fields.Selection([
        ('transfer', 'Chuyển cửa hàng'),
        ('target', 'Chỉ tiêu'),
        ('mass_update', 'Cập nhật hàng loạt'),
        ('export', 'Xuất dữ liệu'),
        ('import', 'Nhập dữ liệu'),
        ('sync', 'Đồng bộ hệ thống HR'),
        ('user', 'Tài khoản người dùng'),
        ('sensitive_view', 'Xem dữ liệu nhạy cảm'),
        ('purge', 'Xoá / che dữ liệu'),
        ('offer', 'Mời nhận việc'),
    ], string='Thao tác', required=True, readonly=True, index=True)
    res_model = fields.Char(string='Đối tượng', readonly=True)
    res_id = fields.Integer(readonly=True)
    res_name = fields.Char(string='Bản ghi', readonly=True)
    old_value = fields.Text(string='Giá trị cũ', readonly=True)
    new_value = fields.Text(string='Giá trị mới', readonly=True)
    note = fields.Text(string='Ghi chú', readonly=True)

    @api.model
    def _log(self, action, record=None, old=None, new=None, note=None):
        vals = {'action': action, 'old_value': old and str(old) or False, 'new_value': new and str(new) or False,
                'note': note or False, 'user_id': self.env.user.id}
        if record:
            vals.update({'res_model': record._name, 'res_id': record.id, 'res_name': record.display_name})
        return self.sudo().create(vals)

    def write(self, vals):
        raise UserError(_('Nhật ký kiểm tra không sửa được.'))

    def unlink(self):
        raise UserError(_('Nhật ký kiểm tra không xoá được.'))


class HeadcountTarget(models.Model):
    """Chỉ tiêu tuyển theo tháng (BRD: Monthly headcount target) — theo cửa hàng × vị trí × loại hình."""
    _name = 'sapiones.headcount.target'
    _description = 'Chỉ tiêu tuyển dụng theo tháng'
    _order = 'month desc, store_id'
    _inherit = ['mail.thread']

    month = fields.Date(string='Tháng', required=True, tracking=True,
                        default=lambda self: fields.Date.context_today(self).replace(day=1))
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng', required=True, tracking=True, index=True)
    region_id = fields.Many2one(related='store_id.region_id', store=True, string='Vùng')
    job_title = fields.Char(string='Vị trí', required=True, tracking=True)
    employment_type = fields.Selection([('full_time', 'Toàn thời gian'), ('part_time', 'Bán thời gian')],
                                       string='Loại hình', default='full_time', required=True, tracking=True)
    target = fields.Integer(string='Chỉ tiêu', required=True, tracking=True)

    _uniq = models.Constraint('unique(month, store_id, job_title, employment_type)',
                              'Đã có chỉ tiêu cho cửa hàng / vị trí / loại hình trong tháng này.')

    @api.model_create_multi
    def create(self, vals_list):
        for v in vals_list:
            if v.get('month'):
                v['month'] = fields.Date.to_date(v['month']).replace(day=1)
        recs = super().create(vals_list)
        for r in recs:
            self.env['sapiones.ats.audit']._log('target', r, None, r.target, note=_('Tạo chỉ tiêu'))
        return recs

    def write(self, vals):
        if vals.get('month'):
            vals['month'] = fields.Date.to_date(vals['month']).replace(day=1)
        old = {r.id: r.target for r in self}
        res = super().write(vals)
        if 'target' in vals:
            for r in self:
                self.env['sapiones.ats.audit']._log('target', r, old[r.id], r.target)
        return res
