# -*- coding: utf-8 -*-
"""Kéo thả nhiều tệp CV / zip / Excel mẫu → một lô nhập (xem trước rồi mới nhập)."""
import base64
import io

from odoo import fields, models, _
from odoo.exceptions import UserError

from ..models.cv_import import FILE_MAX, BATCH_MAX_FILES, safe_unzip
from .c_wizards import _download, _xlsx

EXCEL_HEADER = ['Họ tên*', 'Điện thoại', 'Email', 'Mã tin tuyển (YC-xxxx)', 'Bên chuyển hồ sơ (để trống nếu ứng viên tự gửi)',
                'Ghi chú', 'Tên tệp CV (trong zip tải cùng)']
EXCEL_SAMPLE = [['Nguyễn Văn A', '0901234567', 'a@example.com', 'YC-0002', 'Công ty giới thiệu X', '', 'Nguyen-Van-A.pdf']]


class CvImportWizard(models.TransientModel):
    _name = 'sapiones.cv.import.wizard'
    _description = 'Nhập hồ sơ ứng viên hàng loạt'

    attachment_ids = fields.Many2many('ir.attachment', string='Tệp CV, zip hoặc Excel mẫu')
    requisition_id = fields.Many2one('sapiones.recruitment.requisition', string='Gắn vào tin tuyển',
                                     domain="[('state', '=', 'approved')]")
    transfer_party = fields.Char(string='Hồ sơ do bên thứ ba chuyển tới (tên đơn vị / người)',
                                 help='Để trống nếu ứng viên tự gửi CV cho công ty.')
    transfer_agreement = fields.Boolean(string='Đã có thoả thuận chuyển giao dữ liệu với bên này (NĐ 356/2025 Điều 7)')

    def action_template(self):
        return _download(self.env, _xlsx(EXCEL_HEADER, EXCEL_SAMPLE, 'Ung vien'), 'mau_nhap_ung_vien_hang_loat.xlsx')

    def _excel_rows(self, data):
        import openpyxl
        try:
            ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        except Exception:
            raise UserError(_('Không đọc được tệp Excel. Hãy dùng tệp .xlsx theo mẫu.'))
        out = []
        for i, r in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                continue
            v = [('' if x is None else str(int(x) if isinstance(x, float) and x.is_integer() else x).strip())
                 for x in (list(r) + [None] * 7)[:7]]
            if any(v):
                out.append((i + 1, v))
        return out

    def action_confirm(self):
        self.ensure_one()
        if not self.env.user.has_group('hr.group_hr_user'):
            raise UserError(_('Chỉ HR được nhập hồ sơ hàng loạt.'))
        if not self.attachment_ids:
            raise UserError(_('Chọn ít nhất một tệp.'))
        files, excels, notes = [], [], []
        budget = {'files': 0, 'bytes': 0}
        for a in self.attachment_ids:
            data = base64.b64decode(a.datas or b'')
            name = a.name or 'tep'
            low = name.lower()
            if low.endswith('.zip'):
                got, errs = safe_unzip(data, budget)
                files += got
                notes += errs
            elif low.endswith('.xlsx'):
                excels.append((name, data))
            else:
                if len(data) > FILE_MAX:
                    notes.append(_('Bỏ qua "%s": quá 10 MB.') % name)
                    continue
                if budget['files'] >= BATCH_MAX_FILES:
                    notes.append(_('Quá %s tệp/lô, bỏ phần còn lại.') % BATCH_MAX_FILES)
                    break
                budget['files'] += 1
                files.append((name, data))
        batch = self.env['sapiones.cv.import.batch'].create({
            'source': 'excel' if excels else 'upload', 'requisition_id': self.requisition_id.id or False,
            'note': '\n'.join(notes) or False})
        by_name = {n.lower(): d for n, d in files}
        used = set()
        Req = self.env['sapiones.recruitment.requisition']
        for xname, xdata in excels:
            for row_no, v in self._excel_rows(xdata):
                req = Req._by_intake_code(v[3]) if v[3] else self.requisition_id
                cvname = v[6]
                data = by_name.get(cvname.lower()) if cvname else None
                if cvname and data is None:
                    notes.append(_('Dòng %(r)s: không thấy tệp "%(f)s" trong zip.', r=row_no, f=cvname))
                if data is not None:
                    used.add(cvname.lower())
                line = batch._add_cv(cvname or '', data, origin=_('%(x)s dòng %(r)s%(s)s', x=xname, r=row_no,
                                                                   s=(' · ' + v[4]) if v[4] else ''),
                                     requisition=req, name=v[0], phone=v[1], email=v[2],
                                     transfer_party=v[4] or self.transfer_party,
                                     transfer_agreement=self.transfer_agreement)
                if v[3] and not req:
                    line.requisition_id = False
                    line.message = _('Không có tin mã %s. Chọn tin tuyển.') % v[3]
                if v[5]:
                    line.origin = (line.origin + ' · ' + v[5])[:250]
        for name, data in files:
            if name.lower() in used:
                continue
            batch._add_cv(name, data, origin=name, transfer_party=self.transfer_party,
                          transfer_agreement=self.transfer_agreement)
        batch.note = '\n'.join(notes) or False
        return {'type': 'ir.actions.act_window', 'res_model': batch._name, 'res_id': batch.id, 'view_mode': 'form',
                'name': batch.name}
