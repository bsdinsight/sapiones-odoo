# -*- coding: utf-8 -*-
"""Nhập dữ liệu từ Excel theo mẫu (BRD FR8.1): vùng, cửa hàng, người dùng, chỉ tiêu, ứng viên walk-in.
Xem trước, báo lỗi theo từng dòng, tải tệp lỗi; chỉ nhập các dòng hợp lệ."""
import base64
import io
import re
from datetime import date, datetime

from odoo import fields, models, _
from odoo.exceptions import AccessError, UserError

from .c_wizards import _download, _xlsx

TEMPLATES = {
    'region': (['Mã vùng*', 'Tên vùng*'], [['MN', 'Miền Nam']]),
    'store': (['Mã cửa hàng*', 'Tên cửa hàng*', 'Mã vùng*', 'Địa chỉ', 'Email cửa hàng trưởng (phân cách ;)'],
              [['Q7', 'Cửa hàng Quận 7', 'MN', '123 Nguyễn Thị Thập, TP.HCM', 'sm.q7@congty.vn']]),
    'user': (['Họ tên*', 'Email đăng nhập*', 'Vai trò* (HR / CHT)', 'Mã cửa hàng (CHT, phân cách ;)',
              'Mã vùng (HR, phân cách ;)'],
             [['Nguyễn Văn A', 'sm.q7@congty.vn', 'CHT', 'Q7', ''], ['Trần Thị B', 'hr.mn@congty.vn', 'HR', '', 'MN']]),
    'target': (['Tháng* (MM/YYYY)', 'Mã cửa hàng*', 'Vị trí*', 'Loại hình (Toàn thời gian / Bán thời gian)', 'Chỉ tiêu*'],
               [['12/2026', 'Q7', 'Nhân viên bán hàng', 'Toàn thời gian', 5]]),
    'walkin': (['Họ tên*', 'Điện thoại*', 'Email', 'Mã cửa hàng*', 'Vị trí ứng tuyển*', 'Đã ký đồng ý xử lý dữ liệu* (Có / Không)',
                'Ghi chú'],
               [['Lê Văn C', '0901111222', '', 'Q7', 'Nhân viên bán hàng', 'Có', 'Đến trực tiếp cửa hàng']]),
}
LABELS = {'region': 'Vùng', 'store': 'Cửa hàng', 'user': 'Người dùng', 'target': 'Chỉ tiêu tháng', 'walkin': 'Ứng viên walk-in'}


def _s(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (datetime, date)):
        return v.strftime('%m/%Y')
    return str(v).strip()


class AtsImportWizard(models.TransientModel):
    _name = 'sapiones.ats.import.wizard'
    _description = 'Nhập dữ liệu tuyển dụng từ Excel'

    kind = fields.Selection([(k, v) for k, v in LABELS.items()], string='Loại dữ liệu', required=True, default='store')
    file = fields.Binary(string='Tệp Excel (.xlsx)')
    filename = fields.Char()
    line_ids = fields.One2many('sapiones.ats.import.line', 'wizard_id', string='Xem trước')
    previewed = fields.Boolean()
    ok_count = fields.Integer(string='Dòng hợp lệ', readonly=True)
    error_count = fields.Integer(string='Dòng lỗi', readonly=True)
    done_info = fields.Char(readonly=True)

    def _check(self):
        need = 'hr.group_hr_manager' if self.kind in ('user', 'region', 'store') else 'hr.group_hr_user'
        if not self.env.user.has_group(need):
            raise AccessError(_('Bạn không có quyền nhập loại dữ liệu này.'))

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('Nhập dữ liệu từ Excel')}

    def action_template(self):
        header, sample = TEMPLATES[self.kind]
        return _download(self.env, _xlsx(header, sample, LABELS[self.kind]), 'mau_nhap_%s.xlsx' % self.kind)

    def _rows(self):
        if not self.file:
            raise UserError(_('Chọn tệp Excel.'))
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(base64.b64decode(self.file)), read_only=True, data_only=True)
        except Exception:
            raise UserError(_('Không đọc được tệp. Hãy dùng tệp .xlsx theo mẫu.'))
        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        width = len(TEMPLATES[self.kind][0])
        out = []
        for i, r in enumerate(rows[1:], start=2):
            vals = [_s(x) for x in (list(r) + [None] * width)[:width]]
            if any(vals):
                out.append((i, vals))
        return out

    # ------------------------------------------------------------------ kiểm từng dòng
    def _validate(self, kind, v):
        """Trả về (dict dữ liệu đã chuẩn hoá, lỗi | None)."""
        Store = self.env['sapiones.store'].sudo()
        Region = self.env['sapiones.store.region'].sudo()
        if kind == 'region':
            if not v[0] or not v[1]:
                return None, _('Thiếu mã vùng hoặc tên vùng')
            return {'code': v[0], 'name': v[1]}, None
        if kind == 'store':
            if not (v[0] and v[1] and v[2]):
                return None, _('Thiếu mã cửa hàng, tên hoặc mã vùng')
            region = Region.search([('code', '=', v[2])], limit=1)
            if not region:
                return None, _('Không có vùng mã "%s"') % v[2]
            emails = [e.strip().lower() for e in v[4].split(';') if e.strip()]
            users = self.env['res.users'].sudo().search([('login', 'in', emails)])
            missing = set(emails) - set(users.mapped('login'))
            if missing:
                return None, _('Chưa có tài khoản: %s (nhập "Người dùng" trước)') % ', '.join(sorted(missing))
            return {'code': v[0], 'name': v[1], 'region_id': region.id, 'address': v[3] or False,
                    'manager_ids': users.ids}, None
        if kind == 'user':
            if not (v[0] and v[1] and v[2]):
                return None, _('Thiếu họ tên, email hoặc vai trò')
            if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', v[1]):
                return None, _('Email không hợp lệ')
            role = {'HR': 'hr', 'CHT': 'sm', 'HR+CHT': 'both', 'CHT+HR': 'both'}.get(v[2].upper().replace(' ', ''))
            if not role:
                return None, _('Vai trò phải là HR, CHT hoặc HR+CHT')
            scodes = [x.strip() for x in v[3].split(';') if x.strip()]
            rcodes = [x.strip() for x in v[4].split(';') if x.strip()]
            stores, regions = Store.search([('code', 'in', scodes)]), Region.search([('code', 'in', rcodes)])
            if set(scodes) - set(stores.mapped('code')):
                return None, _('Không có cửa hàng: %s') % ', '.join(sorted(set(scodes) - set(stores.mapped('code'))))
            if set(rcodes) - set(regions.mapped('code')):
                return None, _('Không có vùng: %s') % ', '.join(sorted(set(rcodes) - set(regions.mapped('code'))))
            existing = self.env['res.users'].sudo().with_context(active_test=False).search([('login', '=', v[1].lower())], limit=1)
            if existing and existing.has_group('base.group_system'):
                return None, _('Không sửa tài khoản quản trị hệ thống qua nhập liệu')
            return {'name': v[0], 'email': v[1].lower(), 'role': role, 'store_ids': stores.ids,
                    'region_ids': regions.ids, 'user_id': existing.id}, None
        if kind == 'target':
            m = re.match(r'^(\d{1,2})[/\-](\d{4})$', v[0])
            if not m or not 1 <= int(m.group(1)) <= 12:
                return None, _('Tháng phải dạng MM/YYYY')
            store = Store.search([('code', '=', v[1])], limit=1)
            if not store:
                return None, _('Không có cửa hàng mã "%s"') % v[1]
            if not v[2]:
                return None, _('Thiếu vị trí')
            et = {'': 'full_time', 'toàn thời gian': 'full_time', 'bán thời gian': 'part_time'}.get(v[3].lower())
            if not et:
                return None, _('Loại hình phải là "Toàn thời gian" hoặc "Bán thời gian"')
            try:
                target = int(float(v[4]))
                assert target >= 0
            except Exception:
                return None, _('Chỉ tiêu phải là số nguyên ≥ 0')
            return {'month': date(int(m.group(2)), int(m.group(1)), 1), 'store_id': store.id, 'job_title': v[2],
                    'employment_type': et, 'target': target}, None
        if kind == 'walkin':
            if not (v[0] and v[1] and v[3] and v[4]):
                return None, _('Thiếu họ tên, điện thoại, cửa hàng hoặc vị trí')
            if v[5].strip().lower() not in ('có', 'co', 'x', 'yes'):
                return None, _('Chưa có đồng ý xử lý dữ liệu — không được nhập')
            if len(re.sub(r'\D', '', v[1])) < 9:
                return None, _('Số điện thoại không hợp lệ')
            store = Store.search([('code', '=', v[3])], limit=1)
            if not store:
                return None, _('Không có cửa hàng mã "%s"') % v[3]
            req = self.env['sapiones.recruitment.requisition'].search(
                [('state', '=', 'approved'), ('job_title', 'ilike', v[4]),
                 '|', ('store_ids', '=', False), ('store_ids', 'in', store.id)], limit=1)
            if not req:
                return None, _('Không có yêu cầu tuyển dụng đang mở cho vị trí "%s" tại cửa hàng này') % v[4]
            return {'name': v[0], 'phone': v[1], 'email': v[2] or False, 'store_id': store.id,
                    'requisition_id': req.id, 'note': v[6] or False}, None
        return None, _('Loại dữ liệu không hỗ trợ')

    def action_preview(self):
        self._check()
        self.line_ids.unlink()
        lines = []
        for row_no, vals in self._rows():
            data, err = self._validate(self.kind, vals)
            lines.append({'wizard_id': self.id, 'row_no': row_no, 'raw': ' | '.join(vals),
                          'state': 'error' if err else 'ok', 'message': err or False, 'payload': repr(data) if data else False})
        self.env['sapiones.ats.import.line'].create(lines)
        self.write({'previewed': True, 'ok_count': sum(1 for l in lines if l['state'] == 'ok'),
                    'error_count': sum(1 for l in lines if l['state'] == 'error'), 'done_info': False})
        return self._reopen()

    def action_error_file(self):
        header = list(TEMPLATES[self.kind][0]) + ['Lỗi']
        rows = [l.raw.split(' | ') + [l.message] for l in self.line_ids.filtered(lambda l: l.state == 'error')]
        return _download(self.env, _xlsx(header, rows, 'Loi', error_col=len(header) - 1), 'loi_nhap_%s.xlsx' % self.kind)

    def action_import(self):
        self._check()
        n = 0
        for l in self.line_ids.filtered(lambda l: l.state == 'ok'):
            data, err = self._validate(self.kind, l.raw.split(' | '))      # kiểm lại lúc nhập
            if err:
                l.write({'state': 'error', 'message': err})
                continue
            self._import_row(data)
            l.state = 'done'
            n += 1
        self.env['sapiones.ats.audit']._log('import', None, note=_('Nhập %(k)s: %(n)s dòng (tệp %(f)s)',
                                                                   k=LABELS[self.kind], n=n, f=self.filename or ''))
        self.done_info = _('Đã nhập %s dòng.') % n
        return self._reopen()

    def _import_row(self, d):
        S, R = self.env['sapiones.store'].sudo(), self.env['sapiones.store.region'].sudo()
        if self.kind == 'region':
            rec = R.search([('code', '=', d['code'])], limit=1)
            rec.write(d) if rec else R.create(d)
        elif self.kind == 'store':
            rec = S.search([('code', '=', d['code'])], limit=1)
            vals = dict(d, manager_ids=[(6, 0, d['manager_ids'])])
            rec.write(vals) if rec else S.create(vals)
        elif self.kind == 'user':
            wiz = self.env['sapiones.ats.user.wizard'].create({
                'user_id': d['user_id'] or False, 'name': d['name'], 'email': d['email'], 'role': d['role'],
                'store_ids': [(6, 0, d['store_ids'])], 'region_ids': [(6, 0, d['region_ids'])]})
            wiz.action_confirm()
        elif self.kind == 'target':
            T = self.env['sapiones.headcount.target']
            rec = T.search([('month', '=', d['month']), ('store_id', '=', d['store_id']),
                            ('job_title', '=', d['job_title']), ('employment_type', '=', d['employment_type'])], limit=1)
            rec.write({'target': d['target']}) if rec else T.create(d)
        elif self.kind == 'walkin':
            ch = self.env['sapiones.apply.channel'].sudo().search([('code', '=', 'walkin')], limit=1)
            c = self.env['sapiones.candidate'].create({
                'name': d['name'], 'phone': d['phone'], 'email': d['email'], 'requisition_id': d['requisition_id'],
                'store_id': d['store_id'], 'source': 'other', 'source_channel_id': ch.id or False,
                'consent_id': self.env['sapiones.consent.text'].sudo()._get_active().id or False,
                'consent_at': fields.Datetime.now(), 'consent_user_agent': _('Ký giấy tại cửa hàng (nhập Excel)'),
            })
            c._set_store_prefs(self.env['sapiones.store'].browse(d['store_id']))
            if d.get('note'):
                c.message_post(body=d['note'])


class AtsImportLine(models.TransientModel):
    _name = 'sapiones.ats.import.line'
    _description = 'Dòng xem trước khi nhập'
    _order = 'row_no'

    wizard_id = fields.Many2one('sapiones.ats.import.wizard', required=True, ondelete='cascade')
    row_no = fields.Integer(string='Dòng')
    raw = fields.Char(string='Dữ liệu')
    state = fields.Selection([('ok', 'Hợp lệ'), ('error', 'Lỗi'), ('done', 'Đã nhập')], string='Kiểm tra')
    message = fields.Char(string='Lỗi')
    payload = fields.Text()
