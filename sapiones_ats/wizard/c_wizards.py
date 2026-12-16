# -*- coding: utf-8 -*-
import base64
import io
from datetime import datetime

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

from ..models.candidate import ATS_STATUSES, ATS_TRANSITIONS


def _xlsx(header, rows, sheet='Data', error_col=None):
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {'in_memory': True})
    ws = wb.add_worksheet(sheet)
    bold = wb.add_format({'bold': True, 'bg_color': '#E1F5EE', 'border': 1})
    red = wb.add_format({'font_color': '#C0392B'})
    for i, h in enumerate(header):
        ws.write(0, i, h, bold)
        ws.set_column(i, i, max(14, len(h) + 2))
    for r, row in enumerate(rows, start=1):
        for i, v in enumerate(row):
            ws.write(r, i, v if v is not None else '', red if error_col is not None and i == error_col else None)
    wb.close()
    return buf.getvalue()


def _download(env, data, filename):
    att = env['ir.attachment'].create({'name': filename, 'datas': base64.b64encode(data), 'res_model': False,
                                       'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
    return {'type': 'ir.actions.act_url', 'url': '/web/content/%s?download=true' % att.id, 'target': 'self'}


# =====================================================================================
class CandidateTransferWizard(models.TransientModel):
    _name = 'sapiones.candidate.transfer.wizard'
    _description = 'Chuyển ứng viên sang cửa hàng khác'

    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    store_id = fields.Many2one('sapiones.store', string='Sang cửa hàng', required=True)
    note = fields.Char(string='Lý do')

    def action_confirm(self):
        self.candidate_ids._transfer_to(self.store_id, self.note)
        return {'type': 'ir.actions.act_window_close'}


# =====================================================================================
class OnboardDateWizard(models.TransientModel):
    """FR6.1 — đặt ngày nhận việc cho một hoặc nhiều ứng viên đã đậu (HR hoặc cửa hàng trưởng)."""
    _name = 'sapiones.onboard.date.wizard'
    _description = 'Đặt ngày nhận việc'

    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    onboard_date = fields.Date(string='Ngày nhận việc', required=True)
    send_offer = fields.Boolean(string='Gửi luôn thư mời nhận việc', default=True)

    def action_confirm(self):
        bad = self.candidate_ids.filtered(lambda c: c.ats_status not in ('interview_passed', 'wait_onboard'))
        if bad:
            raise UserError(_('Chỉ đặt ngày nhận việc cho ứng viên đã đậu phỏng vấn: %s') % ', '.join(bad.mapped('name')))
        if self.onboard_date < fields.Date.context_today(self):
            raise UserError(_('Ngày nhận việc không được ở quá khứ.'))
        self.candidate_ids.write({'onboard_date': self.onboard_date})
        if self.send_offer:
            self.candidate_ids.filtered(lambda c: c.ats_status == 'interview_passed').action_send_offer()
        return {'type': 'ir.actions.act_window_close'}


# =====================================================================================
class MassUpdateWizard(models.TransientModel):
    """FR8.3 — cập nhật hàng loạt: kiểm quy tắc trạng thái, xác nhận số ứng viên / số email trước khi chạy,
    có tuỳ chọn không gửi email, ghi nhật ký kiểm tra."""
    _name = 'sapiones.mass.update.wizard'
    _description = 'Cập nhật hàng loạt ứng viên'

    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    action = fields.Selection('_action_selection', string='Thao tác', required=True, default='status')
    new_status = fields.Selection(ATS_STATUSES, string='Trạng thái mới')
    reason_id = fields.Many2one('sapiones.reject.reason', string='Lý do (khi loại)')
    store_id = fields.Many2one('sapiones.store', string='Cửa hàng')
    onboard_date = fields.Date(string='Ngày nhận việc')
    send_email = fields.Boolean(string='Gửi email', default=False)
    template_id = fields.Many2one('mail.template', string='Mẫu email',
                                  domain=[('model', '=', 'sapiones.candidate')])
    checked = fields.Boolean()
    ok_count = fields.Integer(string='Sẽ cập nhật', readonly=True)
    email_count = fields.Integer(string='Sẽ gửi email', readonly=True)
    skip_info = fields.Text(string='Không cập nhật được', readonly=True)

    def _check_rights(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_('Chỉ HR được cập nhật hàng loạt.'))

    @api.model
    def _action_selection(self):
        acts = [('status', 'Đổi trạng thái'), ('store', 'Chuyển cửa hàng'),
                ('onboard_date', 'Đặt ngày nhận việc'), ('email', 'Chỉ gửi email')]
        if not self.env['sapiones.ats.config']._multi_store_on():   # công tắc nhiều cửa hàng tắt
            acts = [a for a in acts if a[0] != 'store']
        return acts

    def _eligible(self):
        ok, skip = self.env['sapiones.candidate'], []
        for c in self.candidate_ids:
            if self.action == 'status':
                if not self.new_status:
                    raise UserError(_('Chọn trạng thái mới.'))
                if c.ats_status == self.new_status:
                    skip.append(_('%s: đã ở trạng thái này') % c.name)
                elif self.new_status not in ATS_TRANSITIONS.get(c.ats_status, set()):
                    skip.append(_('%(n)s: không chuyển được từ "%(f)s"', n=c.name, f=dict(ATS_STATUSES)[c.ats_status]))
                else:
                    ok |= c
            elif self.action == 'onboard_date' and c.ats_status not in ('interview_passed', 'wait_onboard'):
                skip.append(_('%s: chưa đậu phỏng vấn') % c.name)
            elif self.action == 'store' and c.store_id == self.store_id:
                skip.append(_('%s: đã ở cửa hàng này') % c.name)
            else:
                ok |= c
        return ok, skip

    def action_check(self):
        self._check_rights()
        if self.action == 'email' or self.send_email:
            if not self.template_id:
                raise UserError(_('Chọn mẫu email.'))
        if self.action == 'store' and not self.store_id:
            raise UserError(_('Chọn cửa hàng.'))
        if self.action == 'onboard_date' and not self.onboard_date:
            raise UserError(_('Chọn ngày nhận việc.'))
        ok, skip = self._eligible()
        mail = (self.action == 'email' or self.send_email) and ok.filtered(lambda c: c.email and not c.anonymized_at) or []
        self.write({'checked': True, 'ok_count': len(ok), 'email_count': len(mail),
                    'skip_info': '\n'.join(skip) or False})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('Cập nhật hàng loạt — xác nhận')}

    def action_execute(self):
        self._check_rights()
        ok, skip = self._eligible()
        if self.action == 'status':
            if self.new_status in ('screen_failed', 'interview_failed') and self.reason_id:
                ok.write({'reject_reason_id': self.reason_id.id})
            for c in ok:
                c._set_status(self.new_status, note=_('Cập nhật hàng loạt'))
        elif self.action == 'store':
            ok._transfer_to(self.store_id, _('Cập nhật hàng loạt'))
        elif self.action == 'onboard_date':
            ok.write({'onboard_date': self.onboard_date})
        sent = 0
        if (self.action == 'email' or self.send_email) and self.template_id:
            for c in ok.filtered(lambda c: c.email and not c.anonymized_at):
                self.template_id.sudo().send_mail(c.id, force_send=False)
                sent += 1
        label = dict(self._fields['action'].selection)[self.action]
        detail = {'status': self.new_status and dict(ATS_STATUSES)[self.new_status], 'store': self.store_id.display_name,
                  'onboard_date': self.onboard_date and str(self.onboard_date), 'email': self.template_id.name}[self.action]
        self.env['sapiones.ats.audit']._log('mass_update', None, None, detail, _(
            '%(a)s: %(n)s ứng viên (%(ids)s), %(m)s email, %(s)s bỏ qua',
            a=label, n=len(ok), ids=', '.join(str(i) for i in ok.ids[:200]), m=sent, s=len(skip)))
        return {'type': 'ir.actions.act_window_close'}


# =====================================================================================
class AtsUserWizard(models.TransientModel):
    """Tạo tài khoản / sửa phạm vi cho HR và cửa hàng trưởng (Quản lý nhân sự làm, không cần quản trị hệ thống)."""
    _name = 'sapiones.ats.user.wizard'
    _description = 'Tài khoản tuyển dụng'

    user_id = fields.Many2one('res.users', string='Tài khoản', readonly=True)
    name = fields.Char(string='Họ tên', required=True)
    email = fields.Char(string='Email đăng nhập', required=True)
    role = fields.Selection([('sm', 'Cửa hàng trưởng'), ('hr', 'HR'), ('both', 'HR + Cửa hàng trưởng')],
                            string='Vai trò', required=True, default='sm')
    store_ids = fields.Many2many('sapiones.store', string='Cửa hàng quản lý')
    region_ids = fields.Many2many('sapiones.store.region', string='Vùng phụ trách (HR)',
                                  help='Để trống = HR thấy toàn hệ thống.')

    def action_confirm(self):
        if not self.env.user.has_group('hr.group_hr_manager'):
            raise AccessError(_('Chỉ Quản lý nhân sự mới quản lý tài khoản tuyển dụng.'))
        Users = self.env['res.users'].sudo().with_context(no_reset_password=True)
        sm = self.env.ref('sapiones_ats.group_ats_sm')
        hr = self.env.ref('hr.group_hr_user')
        u = self.user_id.sudo()
        if u and (u.has_group('base.group_system') or u == self.env.user):
            raise UserError(_('Không sửa phạm vi của quản trị hệ thống hoặc chính bạn ở đây.'))
        if not u:
            if Users.with_context(active_test=False).search_count([('login', '=', self.email.strip().lower())]):
                raise UserError(_('Email đăng nhập đã có tài khoản.'))
            u = Users.create({'name': self.name, 'login': self.email.strip().lower(), 'email': self.email.strip(),
                              'tz': 'Asia/Ho_Chi_Minh'})
            new = True
        else:
            u.write({'name': self.name})
            new = False
        groups = []
        groups.append((4 if self.role in ('sm', 'both') else 3, sm.id))
        groups.append((4 if self.role in ('hr', 'both') else 3, hr.id))
        u.write({'group_ids': groups, 'ats_store_ids': [(6, 0, self.store_ids.ids)],
                 'ats_region_ids': [(6, 0, self.region_ids.ids if self.role != 'sm' else [])]})
        self.env['sapiones.ats.audit']._log('user', u, None, _('%(r)s; cửa hàng: %(s)s; vùng: %(g)s',
            r=dict(self._fields['role'].selection)[self.role], s=', '.join(self.store_ids.mapped('code')) or '—',
            g=', '.join(self.region_ids.mapped('code')) or '—'), _('Tạo tài khoản') if new else _('Sửa phạm vi'))
        if new:
            u.action_reset_password()           # email mời đặt mật khẩu
        return {'type': 'ir.actions.act_window_close'}


# =====================================================================================
class HrisSyncWizard(models.TransientModel):
    """FR7.3 / FR8.4 — HR chọn ứng viên chờ đồng bộ, bấm Đồng bộ → chạy nền có tiến độ. FR7.8 — xuất tệp dự phòng."""
    _name = 'sapiones.hris.sync.wizard'
    _description = 'Đồng bộ sang hệ thống HR'

    candidate_ids = fields.Many2many('sapiones.candidate', string='Ứng viên')
    eligible_count = fields.Integer(compute='_compute_info', string='Đủ điều kiện')
    blocked_info = fields.Text(compute='_compute_info', string='Chưa đủ điều kiện')
    provider_label = fields.Char(compute='_compute_info', string='Kết nối')

    @api.depends('candidate_ids')
    def _compute_info(self):
        cfg = self.env['sapiones.ats.config']._get()
        for w in self:
            blocked = []
            n = 0
            for c in w.candidate_ids:
                r = c._sync_check()
                if r:
                    blocked.append('%s: %s' % (c.name, '; '.join(r)))
                else:
                    n += 1
            w.eligible_count = n
            w.blocked_info = '\n'.join(blocked) or False
            conn = cfg._connector()
            w.provider_label = ('%s — %s' % (conn.name, dict(conn._fields['kind'].selection)[conn.kind])) if conn \
                else _('Chưa chọn kết nối hệ thống HR — chỉ xuất tệp')

    def _check(self):
        if not self.env.user.has_group('hr.group_hr_user'):
            raise AccessError(_('Chỉ HR được đồng bộ / xuất dữ liệu nhận việc.'))

    def action_sync(self):
        self._check()
        eligible = self.candidate_ids.filtered(lambda c: not c._sync_check())
        if not eligible:
            raise UserError(_('Không có ứng viên nào đủ điều kiện đồng bộ.'))
        conn = self.env['sapiones.ats.config']._get()._connector()
        if not conn or conn.kind == 'file':
            raise UserError(_('Chưa có kết nối API tới hệ thống HR — dùng "Xuất tệp" để nhập tay, hoặc cấu hình ở '
                              'Cấu hình › Kết nối hệ thống HR.'))
        job = self.env['sapiones.hris.sync.job'].create({
            'connector_id': conn.id, 'provider': dict(conn._fields['kind'].selection)[conn.kind],
            'line_ids': [(0, 0, {'candidate_id': c.id}) for c in eligible],
        })
        if len(eligible) <= 20:          # lô nhỏ chạy ngay; lô lớn để cron chạy nền
            job._process()
        return {'type': 'ir.actions.act_window', 'res_model': job._name, 'res_id': job.id, 'view_mode': 'form',
                'target': 'current', 'name': _('Lượt đồng bộ')}

    def action_export(self):
        self._check()
        fields_ = self.env['sapiones.onboard.field'].sudo().search([])
        header = ['Mã ứng viên', 'Họ tên', 'Email', 'Điện thoại', 'Vị trí', 'Loại hình', 'Mã cửa hàng', 'Ngày nhận việc',
                  'Mã trên hệ thống HR'] + [f.code for f in fields_]
        rows = []
        for c in self.candidate_ids.sudo():
            vals = {v.field_id.id: v._plain() for v in c.onboard_value_ids}
            rows.append([c.id, c.name, c.email, c.phone, c.job_title,
                         dict(c._fields['employment_type']._description_selection(self.env)).get(c.employment_type, ''),
                         c.store_id.code, c.onboard_date and c.onboard_date.strftime('%d/%m/%Y'),
                         c.external_hris_id] + [vals.get(f.id, '') for f in fields_])
        self.env['sapiones.ats.audit']._log('export', None, note=_('Xuất tệp nhận việc (dự phòng nhập tay) %s ứng viên')
                                            % len(rows))
        return _download(self.env, _xlsx(header, rows, 'NhanVienMoi'),
                         'nhan_vien_moi_%s.xlsx' % datetime.now().strftime('%Y%m%d_%H%M'))
