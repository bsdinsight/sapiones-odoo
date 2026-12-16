# -*- coding: utf-8 -*-
"""Nhập hồ sơ ứng viên hàng loạt: lô nhập + dòng xem trước, lấy trường tại chỗ, kiểm trùng.

Ba nguồn (hộp thư, kéo thả tệp/zip, Excel) đều tạo dòng trong một lô; HR xem trước, sửa, rồi bấm Nhập.
Lấy họ tên / email / SĐT bằng đọc chữ TẠI CHỖ (không gửi CV cho AI trước khi ứng viên đồng ý cho AI đọc).
Đặc tả: sapiones/docs/tai_lieu_du_an/nhap_ho_so_ung_vien_hang_loat_dac_ta.md.
"""
import base64
import io
import logging
import os
import re
import unicodedata
import zipfile
from datetime import timedelta

from email.utils import parseaddr

from odoo import api, fields, models, _
from odoo.tools import email_normalize
from odoo.exceptions import UserError

from .ai_client import _docx_text, _pdf_text
from .candidate import normalize_phone

_logger = logging.getLogger(__name__)

CV_EXT = ('pdf', 'docx', 'jpg', 'jpeg', 'png')
FILE_MAX = 10 * 1024 * 1024
BATCH_MAX_FILES = 200
ZIP_MAX_TOTAL = 200 * 1024 * 1024
KEEP_REJECTED_DAYS = 7

EMAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
PHONE_RE = re.compile(r'(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){9}(?!\d)')
NOT_NAME = re.compile(r'\b(cv|curriculum|vitae|resume|hồ sơ|ho so|sơ yếu|lý lịch|ứng tuyển|ung tuyen|thông tin|'
                      r'objective|mục tiêu|contact|liên hệ|email|phone|điện thoại|địa chỉ|address|kinh nghiệm)\b', re.I)
NAME_WORD = re.compile(r"^[^\W\d_]{1,12}$", re.U)


# ------------------------------------------------------------------ lấy trường tại chỗ
def _vn_phone(text):
    for m in PHONE_RE.finditer(text or ''):
        p = normalize_phone(m.group(0))
        if len(p) == 10 and p[0] == '0' and p[1] in '35789':
            return p
    return ''


def _looks_like_name(line):
    line = re.sub(r'\s+', ' ', (line or '').strip(' -–:|•\t'))
    if not line or NOT_NAME.search(line) or len(line) > 50:
        return ''
    words = line.split(' ')
    if not 2 <= len(words) <= 5 or not all(NAME_WORD.match(w) for w in words):
        return ''
    if not all(w[0].isupper() for w in words):
        return ''
    return ' '.join(w if w.isupper() and len(w) > 1 and not line.isupper() else w.capitalize() for w in words)


def _name_from_filename(filename):
    base = os.path.splitext(os.path.basename(filename or ''))[0]
    base = re.sub(r'(?i)\b(cv|resume|ho[ _-]?so|ung[ _-]?tuyen|final|new|v\d+)\b', ' ', base)
    words = [w for w in re.split(r'[\s_\-.()]+', base) if w and not w.isdigit()]
    if 2 <= len(words) <= 5 and all(NAME_WORD.match(w) for w in words):
        return ' '.join(w.capitalize() for w in words)
    return ''


def extract_fields(data, filename, sender_name=None):
    """→ dict(name, email, phone, has_text). Chỉ đọc chữ tại chỗ (PDF có lớp chữ, DOCX); ảnh/scan → has_text False."""
    ext = (filename or '').rsplit('.', 1)[-1].lower()
    text = ''
    if ext == 'pdf' or data[:4] == b'%PDF':
        text = _pdf_text(data)
    elif ext == 'docx':
        text = _docx_text(data)
    text = unicodedata.normalize('NFC', text or '')
    has_text = len(text.strip()) >= 40
    name = ''
    for line in text.splitlines()[:15]:
        name = _looks_like_name(line)
        if name:
            break
    name = name or _name_from_filename(filename) or (sender_name or '').strip()
    emails = [e for e in EMAIL_RE.findall(text) if not e.lower().endswith(('.png', '.jpg'))]
    return {'name': name[:120], 'email': (emails[0].lower() if emails else ''), 'phone': _vn_phone(text),
            'has_text': has_text}


def cv_ok(data, filename):
    ext = (filename or '').rsplit('.', 1)[-1].lower()
    if ext not in CV_EXT:
        return False
    if ext == 'pdf':
        return data[:4] == b'%PDF'
    if ext == 'docx':
        return data[:2] == b'PK'
    if ext in ('jpg', 'jpeg'):
        return data[:3] == b'\xff\xd8\xff'
    return data[:4] == b'\x89PNG'


def safe_unzip(data, budget):
    """Giải nén trong bộ nhớ: bỏ thư mục con lồng zip, chặn '..' và đường dẫn tuyệt đối, bỏ tệp ẩn,
    giới hạn tổng dung lượng/số tệp. budget = dict(files, bytes) dùng chung cho cả lô. → [(tên, bytes)], [lỗi]."""
    out, errs = [], []
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return [], [_('Tệp zip hỏng.')]
    for info in z.infolist():
        name = info.filename.replace('\\', '/')
        base = os.path.basename(name)
        if info.is_dir() or not base:
            continue
        if name.startswith('/') or '..' in name.split('/'):
            errs.append(_('Bỏ qua "%s": đường dẫn không an toàn.') % name)
            continue
        if name.startswith('__MACOSX/') or base.startswith('.'):
            continue
        if base.lower().endswith('.zip'):
            errs.append(_('Bỏ qua "%s": không nhận zip lồng trong zip.') % base)
            continue
        if info.file_size > FILE_MAX:
            errs.append(_('Bỏ qua "%s": quá 10 MB.') % base)
            continue
        if budget['files'] >= BATCH_MAX_FILES or budget['bytes'] + info.file_size > ZIP_MAX_TOTAL:
            errs.append(_('Dừng giải nén: quá %s tệp hoặc 200 MB.') % BATCH_MAX_FILES)
            break
        with z.open(info) as f:
            content = f.read(FILE_MAX + 1)     # không tin file_size khai trong zip
        if len(content) > FILE_MAX:
            errs.append(_('Bỏ qua "%s": quá 10 MB.') % base)
            continue
        budget['files'] += 1
        budget['bytes'] += len(content)
        out.append((base, content))
    return out, errs


# ------------------------------------------------------------------ lô + dòng
class CvImportBatch(models.Model):
    _name = 'sapiones.cv.import.batch'
    _description = 'Lô nhập hồ sơ ứng viên'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='Lô', required=True, default=lambda s: _('Lô nhập %s') % fields.Date.today().strftime('%d/%m/%Y'))
    source = fields.Selection([('email', 'Hộp thư tuyển dụng'), ('upload', 'Tải tệp lên'), ('excel', 'Excel')],
                              string='Nguồn', required=True, default='upload')
    requisition_id = fields.Many2one('sapiones.recruitment.requisition', string='Tin tuyển mặc định')
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company, required=True)
    line_ids = fields.One2many('sapiones.cv.import.line', 'batch_id', string='Hồ sơ')
    note = fields.Text(string='Ghi chú khi đọc tệp', readonly=True)
    count_ready = fields.Integer(compute='_compute_counts', string='Sẵn sàng')
    count_duplicate = fields.Integer(compute='_compute_counts', string='Nghi trùng')
    count_error = fields.Integer(compute='_compute_counts', string='Lỗi')
    count_imported = fields.Integer(compute='_compute_counts', string='Đã nhập')
    inbox_id = fields.Many2one('sapiones.cv.inbox', string='Hộp thư', readonly=True, index=True)

    @api.depends('line_ids.state')
    def _compute_counts(self):
        for b in self:
            st = b.line_ids.mapped('state')
            b.count_ready, b.count_duplicate = st.count('ready'), st.count('duplicate')
            b.count_error, b.count_imported = st.count('error'), st.count('imported')

    def _add_cv(self, filename, data, origin='', sender_name=None, requisition=None, **over):
        """Một tệp CV → một dòng (đã lấy trường + kiểm). over: giá trị ghi đè (từ Excel / email)."""
        self.ensure_one()
        Line = self.env['sapiones.cv.import.line']
        vals = {'batch_id': self.id, 'filename': filename, 'origin': origin[:250],
                'requisition_id': (requisition or self.requisition_id).id or False}
        if data is not None:
            if len(data) > FILE_MAX or not cv_ok(data, filename):
                vals.update({'state': 'error', 'message': _('Tệp không nhận (chỉ PDF, DOCX, JPG, PNG; tối đa 10 MB) hoặc hỏng.')})
                return Line.create(vals)
            f = extract_fields(data, filename, sender_name)
            vals.update({'cv': base64.b64encode(data), 'name': f['name'], 'email': f['email'], 'phone': f['phone'],
                         'has_text': f['has_text']})
        vals.update({k: v for k, v in over.items() if v})
        line = Line.create(vals)
        line._recheck()
        return line

    def action_import(self):
        self.ensure_one()
        n = 0
        for l in self.line_ids.filtered(lambda l: l.state in ('ready', 'duplicate')):
            l._recheck()
            if l.state == 'ready' or (l.state == 'duplicate' and l.dup_action in ('attach', 'create')):
                l._do_import()
                n += 1
            elif l.state == 'duplicate' and l.dup_action == 'skip':
                l.write({'state': 'skipped', 'message': _('HR chọn bỏ qua (trùng).')})
        self.env['sapiones.ats.audit']._log('import', None, note=_('Nhập hồ sơ hàng loạt %(b)s: %(n)s hồ sơ', b=self.name, n=n))
        self.message_post(body=_('Đã nhập %s hồ sơ.') % n)
        return True

    @api.model
    def _cron_cleanup(self):
        """Dòng bỏ qua/lỗi: xoá tệp CV sau 7 ngày."""
        old = fields.Datetime.now() - timedelta(days=KEEP_REJECTED_DAYS)
        self.env['sapiones.cv.import.line'].sudo().search(
            [('state', 'in', ('skipped', 'error')), ('create_date', '<', old), ('cv', '!=', False)]).write({'cv': False})


class CvImportLine(models.Model):
    _name = 'sapiones.cv.import.line'
    _description = 'Hồ sơ trong lô nhập'
    _order = 'batch_id, id'

    batch_id = fields.Many2one('sapiones.cv.import.batch', required=True, ondelete='cascade', index=True)
    filename = fields.Char(string='Tệp')
    cv = fields.Binary(string='CV', attachment=True)
    has_text = fields.Boolean(string='Đọc được chữ')
    origin = fields.Char(string='Nguồn chi tiết')
    name = fields.Char(string='Họ tên')
    email = fields.Char(string='Email')
    phone = fields.Char(string='SĐT')
    requisition_id = fields.Many2one('sapiones.recruitment.requisition', string='Tin tuyển')
    state = fields.Selection([('ready', 'Sẵn sàng'), ('duplicate', 'Nghi trùng'), ('error', 'Lỗi'),
                              ('imported', 'Đã nhập'), ('skipped', 'Bỏ qua')], string='Trạng thái', default='ready',
                             required=True, index=True)
    message = fields.Char(string='Ghi chú')
    dup_candidate_id = fields.Many2one('sapiones.candidate', string='Trùng với')
    dup_action = fields.Selection([('skip', 'Bỏ qua'), ('attach', 'Thêm CV vào hồ sơ cũ'), ('create', 'Vẫn tạo mới')],
                                  string='Xử lý trùng', default='skip')
    candidate_id = fields.Many2one('sapiones.candidate', string='Hồ sơ đã tạo', readonly=True)
    sender_email = fields.Char(string='Email người gửi', index=True)
    transfer_party = fields.Char(string='Bên chuyển hồ sơ', help='Đơn vị tuyển dụng / người giới thiệu gửi CV này.')
    transfer_agreement = fields.Boolean(string='Đã có thoả thuận chuyển giao dữ liệu',
                                        help='NĐ 356/2025 Điều 7: bên chuyển và bên nhận phải có thoả thuận chuyển giao.')

    def write(self, vals):
        res = super().write(vals)
        if {'name', 'email', 'phone', 'requisition_id', 'transfer_party', 'transfer_agreement'} & set(vals) and not self.env.context.get('cv_no_recheck'):
            self.filtered(lambda l: l.state not in ('imported', 'skipped'))._recheck()
        return res

    def _recheck(self):
        Cand = self.env['sapiones.candidate'].with_context(active_test=False).sudo()
        for l in self.with_context(cv_no_recheck=True):
            if l.state in ('imported', 'skipped'):
                continue
            email = (l.email or '').strip().lower()
            phone = normalize_phone(l.phone)
            vals = {'email': email or False, 'phone': phone or (l.phone or False), 'dup_candidate_id': False}
            if not l.cv and l.batch_id.source != 'excel':
                vals.update({'state': 'error', 'message': l.message or _('Không có CV.')})
            elif not l.name:
                vals.update({'state': 'error', 'message': _('Thiếu họ tên.') if l.has_text or not l.cv
                             else _('CV dạng ảnh: nhập tay họ tên và liên hệ.')})
            elif not (email or phone):
                vals.update({'state': 'error', 'message': _('Thiếu email và SĐT.') if l.has_text or not l.cv
                             else _('CV dạng ảnh: nhập tay họ tên và liên hệ.')})
            elif not l.requisition_id:
                vals.update({'state': 'error', 'message': _('Chọn tin tuyển cho hồ sơ này.')})
            elif l.transfer_party and not l.transfer_agreement:
                vals.update({'state': 'error', 'message': _('CV do "%s" chuyển tới: cần xác nhận đã có thoả thuận '
                                                            'chuyển giao dữ liệu.') % l.transfer_party})
            else:
                keys = ([('phone_normalized', '=', phone)] if phone else []) + ([('email', '=ilike', email)] if email else [])
                other = Cand.search([('anonymized_at', '=', False)] + ['|'] * (len(keys) - 1) + keys, order='id', limit=1)
                twin = l.batch_id.line_ids.filtered(lambda x: x.id < l.id and x.state not in ('skipped', 'error') and (
                    (phone and normalize_phone(x.phone) == phone) or (email and (x.email or '').lower() == email)))[:1]
                if twin:
                    vals.update({'state': 'skipped', 'message': _('Trùng người với dòng "%s" trong lô.') % (twin.filename or twin.name)})
                elif other:
                    why = _('cùng SĐT') if phone and other.phone_normalized == phone else _('cùng email')
                    vals.update({'state': 'duplicate', 'dup_candidate_id': other.id,
                                 'message': _('Đã có hồ sơ %(n)s (#%(i)s), %(w)s.', n=other.name, i=other.id, w=why)})
                else:
                    vals.update({'state': 'ready', 'message': False if l.has_text or not l.cv else _('CV dạng ảnh: kiểm lại họ tên.')})
            l.write(vals)

    def _channel(self):
        code = {'email': 'import_email', 'upload': 'import_upload', 'excel': 'import_excel'}[self.batch_id.source]
        return self.env['sapiones.apply.channel'].sudo().search([('code', '=', code)], limit=1)

    def _do_import(self):
        self.ensure_one()
        Cand = self.env['sapiones.candidate']
        if self.state == 'duplicate' and self.dup_action == 'attach':
            old = self.dup_candidate_id
            att = self.env['ir.attachment'].create({'name': self.filename or 'cv', 'datas': self.cv,
                                                    'res_model': old._name, 'res_id': old.id}) if self.cv else False
            old.message_post(body=_('CV mới từ lô nhập "%(b)s" (%(o)s).', b=self.batch_id.name, o=self.origin or self.filename),
                             attachment_ids=att.ids if att else [])
            self.with_context(cv_no_recheck=True).write({'state': 'imported', 'candidate_id': old.id,
                                                         'message': _('Đã thêm CV vào hồ sơ cũ.')})
            return old
        ch = self._channel()
        vals = {'name': self.name, 'email': self.email or False, 'phone': self.phone or False,
                'requisition_id': self.requisition_id.id or False, 'source': 'import',
                'source_channel_id': ch.id or False, 'cv_import_line_id': self.id,
                'transfer_party': self.transfer_party or False}
        # CV ở lại dòng nhập cho tới khi ứng viên đồng ý (Luật 91/2025 Đ11.1): hồ sơ chờ chỉ có tên + liên hệ
        cand = Cand.with_context(ats_import=True).create(vals)
        # chưa có đồng ý: chỉ dùng để xin đồng ý; đồng ý xong mới vào "Chờ HR xem xét"
        cand._request_import_consent()
        cand.message_post(body=_('Nhập từ lô "%(b)s" · %(o)s', b=self.batch_id.name, o=self.origin or self.filename or ''),
                          message_type='notification')
        self.with_context(cv_no_recheck=True).write({'state': 'imported', 'candidate_id': cand.id})
        return cand


class CandidateImportSource(models.Model):
    _inherit = 'sapiones.candidate'

    source = fields.Selection(selection_add=[('import', 'Nhập hàng loạt')], ondelete={'import': 'set default'})
    cv_import_line_id = fields.Many2one('sapiones.cv.import.line', string='Nhập từ dòng', readonly=True, copy=False)
    cv_import_batch_id = fields.Many2one(related='cv_import_line_id.batch_id', string='Nhập từ lô')


class RequisitionIntakeCode(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    intake_code = fields.Char(string='Mã nhận hồ sơ', compute='_compute_intake_code', store=True, index=True,
                              help='Dán vào bài đăng ngoài: ứng viên ghi mã này ở tiêu đề email, hoặc gửi tới '
                                   'tuyendung+<mã>@… để hồ sơ tự gắn đúng tin.')

    @api.depends('create_date')
    def _compute_intake_code(self):
        for r in self:
            r.intake_code = 'YC-%04d' % r.id if r.id else False

    @api.model
    def _by_intake_code(self, code):
        code = (code or '').strip().upper()
        return self.sudo().search([('intake_code', '=', code)], limit=1) if code else self.browse()


# ------------------------------------------------------------------ đồng ý cho hồ sơ nhập từ nguồn ngoài
# Luật 91/2025/QH15 Đ11.1, Đ25.1b-c, Đ9.3-4; NĐ 356/2025 Đ6, Đ7 — xem đặc tả mục 6.
class AtsConfigConsentWait(models.Model):
    _inherit = 'sapiones.ats.config'

    import_consent_days = fields.Integer(string='Chờ ứng viên nhập từ nguồn ngoài đồng ý (ngày)', default=14,
                                         help='Hết hạn không đồng ý thì xoá CV và thông tin liên hệ. '
                                              'Không phản hồi không được coi là đồng ý (Luật 91/2025 Đ9.4d).')


class CandidateImportConsent(models.Model):
    _inherit = 'sapiones.candidate'

    import_consent_state = fields.Selection([('pending', 'Chờ đồng ý'), ('given', 'Đã đồng ý'),
                                             ('refused', 'Từ chối'), ('expired', 'Hết hạn, đã xoá')],
                                            string='Đồng ý (hồ sơ nhập)', readonly=True, copy=False, index=True, tracking=True)
    import_consent_token = fields.Char(copy=False, index=True, groups='base.group_system')
    import_consent_sent_at = fields.Datetime(string='Gửi xin đồng ý lúc', readonly=True, copy=False)
    import_consent_reminded = fields.Boolean(readonly=True, copy=False)
    import_consent_hr_warned = fields.Boolean(readonly=True, copy=False)
    import_consent_deadline = fields.Datetime(string='Hạn đồng ý', readonly=True, copy=False)
    consent_keep = fields.Boolean(string='Đồng ý giữ hồ sơ cho vị trí khác', readonly=True, copy=False)
    consent_keep_asked = fields.Boolean(string='Đã hỏi riêng mục "giữ hồ sơ"', readonly=True, copy=False,
                                        help='Văn bản đồng ý có ô riêng "giữ hồ sơ cho vị trí khác". '
                                             'Không chọn ô đó → không trúng tuyển thì xoá ngay (Luật 91/2025 Đ25.1c).')
    withdrawn_at = fields.Datetime(string='Ứng viên rút hồ sơ lúc', readonly=True, copy=False)
    consent_record = fields.Text(string='Bản ghi đồng ý', compute='_compute_consent_record',
                                 help='In / sao chép được: nguyên văn, phiên bản, thời điểm, các mục đã chọn (Luật 91/2025 Đ9.3).')

    def _compute_consent_record(self):
        from odoo.tools import html2plaintext
        for c in self:
            if c.jb_consent_text if 'jb_consent_text' in c._fields else False:
                body = c.jb_consent_text
                head = _('Đồng ý trên Sapiones Tuyển dụng, phiên bản %s') % (c.jb_consent_version or '')
            elif c.consent_id:
                body = html2plaintext(c.consent_id.body or '')
                if c.consent_id.ai_body:
                    body += '\n\n' + html2plaintext(c.consent_id.ai_body)
                head = _('Văn bản: %s') % c.consent_id.display_name
            else:
                c.consent_record = False
                continue
            marks = [_('[x] Xử lý hồ sơ cho vị trí ứng tuyển'),
                     ('[x] ' if c.consent_keep else '[ ] ') + _('Giữ hồ sơ cho vị trí khác') if c.consent_keep_asked else '',
                     ('[x] ' if c.consent_ai else '[ ] ') + _('AI đọc CV / phỏng vấn AI')]
            when = c.consent_at and fields.Datetime.to_string(c.consent_at) or ''
            how = dict(c._fields['consent_method'].selection).get(c.consent_method) if c.consent_method else ''
            c.consent_record = '\n'.join(filter(None, [head, _('Thời điểm (UTC): %s') % when, how, '', body, ''] + marks))
    consent_method = fields.Selection([('web', 'Ứng viên bấm trên trang'), ('paper', 'Giấy có chữ ký'),
                                       ('email', 'Email trả lời'), ('recording', 'Ghi âm cuộc gọi')],
                                      string='Cách đồng ý', readonly=True, copy=False)
    consent_evidence_id = fields.Many2one('ir.attachment', string='Bằng chứng đồng ý', readonly=True, copy=False)
    consent_recorded_by = fields.Many2one('res.users', string='Người ghi nhận', readonly=True, copy=False)
    transfer_party = fields.Char(string='Bên chuyển hồ sơ', readonly=True, copy=False)

    # ---- chặn xử lý khi chưa đồng ý (chỉ được dùng để xin đồng ý) ----
    def _import_consent_blocked(self):
        return self.filtered(lambda c: c.import_consent_state in ('pending', 'refused', 'expired'))

    def write(self, vals):
        if 'ats_status' in vals and not self.env.context.get('ats_consent_ok') and self._import_consent_blocked():
            raise UserError(_('Hồ sơ nhập từ nguồn ngoài chưa được ứng viên đồng ý xử lý dữ liệu. '
                              'Chỉ dùng hồ sơ để xin đồng ý (Luật 91/2025 Điều 11, 25).'))
        return super().write(vals)

    def action_schedule_prescreen(self):
        if self._import_consent_blocked():
            raise UserError(_('Chờ ứng viên đồng ý xử lý dữ liệu rồi mới hẹn phỏng vấn AI.'))
        return super().action_schedule_prescreen()

    @api.depends('ats_status', 'status_date', 'consent_id.retention_days', 'consent_keep', 'consent_keep_asked',
                 'import_consent_state')
    def _compute_retention_until(self):
        super()._compute_retention_until()
        for c in self:
            # đã được hỏi riêng mà không đồng ý "giữ cho vị trí khác": không tuyển thì xoá ngay (Đ25.1c)
            asked = c.consent_keep_asked or c.import_consent_state == 'given'
            if asked and not c.consent_keep and c.retention_until:
                c.retention_until = c.status_date.date()

    def _withdraw_by_candidate(self):
        """Ứng viên rút đồng ý "xử lý hồ sơ" = rút hồ sơ: ngừng xét, xoá dữ liệu."""
        for c in self.sudo():
            if c.employee_id:
                c.message_post(body=_('Ứng viên rút đồng ý trên sàn nhưng đã thành nhân viên: HR xử lý theo hồ sơ nhân viên.'))
                continue
            c.prescreen_ids.filtered(lambda s: s.state in ('sent', 'in_progress')).action_cancel()
            c.with_context(ats_force=True, ats_consent_ok=True, ats_note=_('Ứng viên rút hồ sơ')).write(
                {'ats_status': 'declined', 'withdrawn_at': fields.Datetime.now()})
            c.message_post(body=_('Ứng viên rút hồ sơ (rút đồng ý xử lý dữ liệu). Đã xoá dữ liệu cá nhân.'))
            c._anonymize()

    # ---- gửi xin đồng ý ----
    def _request_import_consent(self):
        import secrets
        cfg = self.env['sapiones.ats.config']._get(self.env.company)
        tmpl = self.env.ref('sapiones_ats.mail_template_import_consent')
        now = fields.Datetime.now()
        for c in self:
            c.sudo().write({
                'import_consent_state': 'pending', 'import_consent_token': secrets.token_urlsafe(24),
                'import_consent_sent_at': now,
                'import_consent_deadline': now + timedelta(days=max(1, cfg.import_consent_days or 14))})
            if c.email:
                tmpl.sudo().with_context(consent_url=c._import_consent_url()).send_mail(c.id, force_send=False)
            else:
                c.message_post(body=_('Chưa có email: hãy xin đồng ý bằng giấy hoặc ghi âm rồi bấm "Ghi nhận đồng ý".'))

    def _import_consent_url(self):
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        return '%s/dong-y/%s' % (base, self.sudo().import_consent_token)

    @api.model
    def _by_import_consent_token(self, token):
        if not token or len(token) > 64:
            return self.browse()
        return self.sudo().search([('import_consent_token', '=', token)], limit=1)

    def _give_import_consent(self, keep, ai, ip=None, ua=None, method='web', evidence=None):
        self.ensure_one()
        consent = self.env['sapiones.consent.text'].sudo()._get_active()
        self.sudo().write({
            'import_consent_state': 'given', 'consent_id': consent.id or False, 'consent_at': fields.Datetime.now(),
            'consent_ip': ip, 'consent_user_agent': (ua or '')[:250], 'consent_keep': bool(keep),
            'consent_ai': bool(ai) and method == 'web', 'consent_method': method,
            'consent_evidence_id': evidence.id if evidence else False,
            'consent_recorded_by': self.env.user.id if method != 'web' else False})
        line = self.sudo().cv_import_line_id
        if line.cv and not self.cv:
            self.sudo().with_context(ats_force=True).write({'cv': line.cv, 'cv_filename': line.filename})
        line.with_context(cv_no_recheck=True).write({'cv': False})
        self.with_context(ats_consent_ok=True)._set_status('hr_review', note=_('Ứng viên đã đồng ý xử lý dữ liệu'))
        self.message_post(body=_('Ứng viên đã đồng ý xử lý dữ liệu (%s).') % dict(
            self._fields['consent_method'].selection)[method])

    def _refuse_import_consent(self, reason):
        for c in self:
            c.sudo().import_consent_state = 'refused' if reason == 'refused' else 'expired'
            c.sudo().cv_import_line_id.with_context(cv_no_recheck=True).write({'cv': False})
            c._anonymize()

    @api.model
    def _cron_import_consent(self):
        now = fields.Datetime.now()
        S = self.sudo().with_context(active_test=False)
        tmpl = self.env.ref('sapiones_ats.mail_template_import_consent', raise_if_not_found=False)
        for c in S.search([('import_consent_state', '=', 'pending'), ('import_consent_reminded', '=', False),
                           ('import_consent_sent_at', '<=', now - timedelta(days=7)),
                           ('import_consent_deadline', '>', now)]):
            if c.email and tmpl:
                tmpl.with_context(consent_url=c._import_consent_url(), reminder=True).send_mail(c.id, force_send=False)
            c.import_consent_reminded = True
        for c in S.search([('import_consent_state', '=', 'pending'), ('import_consent_hr_warned', '=', False),
                           ('import_consent_deadline', '<=', now + timedelta(days=3)),
                           ('import_consent_deadline', '>', now)]):
            user = c.cv_import_line_id.batch_id.create_uid or c.requisition_id.requested_by
            if user:
                c.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                    summary=_('Ứng viên sắp hết hạn đồng ý'),
                                    note=_('Hết hạn thì hồ sơ bị xoá. Có thể xin đồng ý bằng giấy/ghi âm rồi ghi nhận.'))
            c.import_consent_hr_warned = True
        S.search([('import_consent_state', '=', 'pending'), ('import_consent_deadline', '<=', now)],
                 limit=500)._refuse_import_consent('expired')

    def action_record_consent(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'sapiones.import.consent.wizard', 'view_mode': 'form',
                'target': 'new', 'name': _('Ghi nhận đồng ý'), 'context': {'default_candidate_id': self.id}}

    def action_resend_import_consent(self):
        for c in self.filtered(lambda c: c.import_consent_state == 'pending'):
            c._request_import_consent()


class ImportConsentWizard(models.TransientModel):
    _name = 'sapiones.import.consent.wizard'
    _description = 'Ghi nhận đồng ý ngoài trang web (kèm bằng chứng)'

    candidate_id = fields.Many2one('sapiones.candidate', required=True)
    method = fields.Selection([('paper', 'Giấy có chữ ký'), ('email', 'Email trả lời'), ('recording', 'Ghi âm cuộc gọi')],
                              string='Cách đồng ý', required=True)
    evidence = fields.Binary(string='Bằng chứng (ảnh/scan, email .eml/.pdf, tệp ghi âm)', required=True)
    evidence_name = fields.Char()
    keep = fields.Boolean(string='Ứng viên đồng ý giữ hồ sơ cho vị trí khác')
    note = fields.Char(string='Ghi chú')

    def action_confirm(self):
        self.ensure_one()
        if not self.evidence:
            raise UserError(_('Cần đính kèm bằng chứng kiểm chứng được (Luật 91/2025 Điều 9 khoản 3).'))
        c = self.candidate_id
        att = self.env['ir.attachment'].sudo().create({'name': self.evidence_name or 'bang-chung-dong-y',
                                                       'datas': self.evidence, 'res_model': c._name, 'res_id': c.id})
        c._give_import_consent(self.keep, False, method=self.method, evidence=att)
        if self.note:
            c.message_post(body=self.note)
        return {'type': 'ir.actions.act_window_close'}


# ------------------------------------------------------------------ nguồn (a): hộp thư tuyển dụng
AUTO_SUBJECT = re.compile(r'^(auto(matic)?[ -]?reply|out of (the )?office|tự động trả lời|vắng mặt|undeliver|'
                          r'delivery status|mail delivery|returned mail|thư trả về)', re.I)
AUTO_SENDER = re.compile(r'(mailer-daemon|postmaster|no-?reply|donotreply)@', re.I)
CODE_RE = re.compile(r'\b(YC-\d{4,})\b', re.I)
PLUS_RE = re.compile(r'\+(YC-\d{4,})@', re.I)
SENDER_DAY_MAX = 20
INBOX_EXT = ('.pdf', '.docx', '.jpg', '.jpeg', '.png', '.zip')


class CvInbox(models.Model):
    _name = 'sapiones.cv.inbox'
    _description = 'Hộp thư nhận CV'
    _inherit = ['mail.thread']

    name = fields.Char(string='Tên', required=True)
    server_id = fields.Many2one('fetchmail.server', string='Máy chủ thư đến', required=True, ondelete='restrict',
                                help='Cài đặt › Kỹ thuật › Máy chủ thư đến. Đặt "Tạo bản ghi mới" = Hộp thư nhận CV. '
                                     'Khoá/mật khẩu hộp thư do công ty tự nhập.')
    requisition_id = fields.Many2one('sapiones.recruitment.requisition', string='Tin tuyển mặc định')
    auto_import = fields.Boolean(string='Tự nhập hồ sơ sẵn sàng',
                                 help='Dòng Sẵn sàng có tin tuyển thì nhập luôn (ứng viên nhận email xin đồng ý). '
                                      'Dòng nghi trùng/lỗi vẫn chờ HR.')
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', default=lambda s: s.env.company, required=True)
    batch_count = fields.Integer(compute='_compute_batch_count', string='Lô')

    def _compute_batch_count(self):
        for i in self:
            i.batch_count = self.env['sapiones.cv.import.batch'].search_count([('inbox_id', '=', i.id)])

    def action_batches(self):
        return {'type': 'ir.actions.act_window', 'res_model': 'sapiones.cv.import.batch', 'view_mode': 'list,form',
                'domain': [('inbox_id', '=', self.id)], 'name': self.name}

    # ---- gắn tin tuyển: +mã → [mã] ở tiêu đề → tiêu đề khớp đúng tên MỘT tin đang mở ----
    def _match_requisition(self, msg):
        Req = self.env['sapiones.recruitment.requisition'].sudo()
        for src, rx in ((msg.get('to') or '', PLUS_RE), (msg.get('subject') or '', CODE_RE)):
            m = rx.search(src)
            if m:
                req = Req._by_intake_code(m.group(1))
                if req:
                    return req
        subj = (msg.get('subject') or '').strip().lower()
        if subj:
            open_ = Req.search([('state', '=', 'approved'), ('company_id', '=', self.company_id.id)])
            hits = open_.filtered(lambda r: (r.job_title or '').strip().lower() and (r.job_title or '').strip().lower() in subj)
            if len(hits) == 1:
                return hits
        return Req.browse()

    @api.model
    def message_new(self, msg_dict, custom_values=None):
        server = self.env.context.get('default_fetchmail_server_id')
        inbox = self.sudo().search([('server_id', '=', server)], limit=1) if server else self.browse()
        if not inbox:
            inbox = self.sudo().search([], limit=1)
        if not inbox:
            return super().message_new(msg_dict, custom_values)
        return inbox._receive(msg_dict)

    def message_update(self, msg_dict, update_vals=None):
        return True

    def _receive(self, msg):
        """Một email đến → các dòng trong lô "hộp thư ngày D". Trả về bản ghi để Odoo lưu email vào chatter của nó."""
        self.ensure_one()
        frm = msg.get('email_from') or ''
        sender = (email_normalize(frm) or '').lower()
        subj = msg.get('subject') or ''
        if AUTO_SUBJECT.search(subj.strip()) or AUTO_SENDER.search(frm):
            _logger.info('CV inbox %s: bỏ thư tự động từ %s', self.id, sender)
            return self
        Line = self.env['sapiones.cv.import.line'].sudo()
        today = fields.Datetime.now() - timedelta(days=1)
        if sender and Line.search_count([('sender_email', '=', sender), ('create_date', '>=', today)]) >= SENDER_DAY_MAX:
            _logger.info('CV inbox %s: %s vượt %s email/ngày', self.id, sender, SENDER_DAY_MAX)
            return self
        atts = [a for a in (msg.get('attachments') or []) if (a[0] or '').lower().endswith(INBOX_EXT)]
        req = self._match_requisition(msg)
        if not atts and not req:
            return self     # rác: không đính kèm hợp lệ, tiêu đề không khớp tin nào
        batch = self._today_batch()
        name_hint = parseaddr(frm)[0] or None
        origin = _('Email %(f)s: %(s)s', f=sender, s=subj)[:250]
        common = {'sender_email': sender}
        new = Line.browse()
        notes = []
        budget = {'files': 0, 'bytes': 0}
        for fname, content, *_rest in atts:
            data = content.encode() if isinstance(content, str) else content
            if fname.lower().endswith('.zip'):
                got, errs = safe_unzip(data, budget)
                notes += errs
                for n, d in got:
                    new |= batch._add_cv(n, d, origin=origin, sender_name=name_hint, requisition=req, **common)
            else:
                new |= batch._add_cv(fname, data, origin=origin, sender_name=name_hint, requisition=req, **common)
        # CV không ghi email mà người gửi chính là ứng viên (trùng họ tên) → lấy email người gửi
        def _n(x):
            return ' '.join(unicodedata.normalize('NFKD', x or '').encode('ascii', 'ignore').decode().lower().split())
        for l in new.filtered(lambda l: not l.email and l.name and name_hint and _n(l.name) == _n(name_hint)):
            l.email = sender
        if not atts:
            l = Line.create({'batch_id': batch.id, 'origin': origin, 'name': name_hint, 'email': sender,
                             'requisition_id': (req or batch.requisition_id).id or False, 'sender_email': sender})
            l.write({'state': 'error', 'message': _('Email không có CV đính kèm (xem nội dung email ở lô).')})
            new |= l
        if notes:
            batch.note = '\n'.join(filter(None, [batch.note] + notes))
        if self.auto_import:
            for l in new.filtered(lambda l: l.state == 'ready' and l.requisition_id):
                l._do_import()
        return batch

    def _today_batch(self):
        Batch = self.env['sapiones.cv.import.batch'].sudo()
        d = fields.Date.context_today(self)
        b = Batch.search([('inbox_id', '=', self.id), ('source', '=', 'email'),
                          ('create_date', '>=', fields.Datetime.to_datetime(d))], limit=1)
        return b or Batch.create({'name': _('Hộp thư %(i)s ngày %(d)s', i=self.name, d=d.strftime('%d/%m/%Y')),
                                  'source': 'email', 'inbox_id': self.id, 'company_id': self.company_id.id,
                                  'requisition_id': self.requisition_id.id or False})

    @api.model
    def _cron_cleanup_spam(self):
        """Email rác lưu ở chatter hộp thư: xoá sau 7 ngày."""
        old = fields.Datetime.now() - timedelta(days=KEEP_REJECTED_DAYS)
        msgs = self.env['mail.message'].sudo().search([('model', '=', self._name), ('message_type', '=', 'email'),
                                                       ('create_date', '<', old)])
        msgs.attachment_ids.unlink()
        msgs.unlink()
