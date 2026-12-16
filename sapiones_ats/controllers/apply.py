# -*- coding: utf-8 -*-
"""Form ứng tuyển công khai — ưu tiên điện thoại, không cần tài khoản.

URL: /ung-tuyen/<apply_token>?src=<mã kênh>
"""
import base64
import hashlib
import hmac
import logging
import time
from datetime import timedelta

import socket
import struct

import requests

from odoo import fields, http, _
from odoo.addons.sapiones_ats.models.outbound import outbound_allowed
from odoo.http import request

_logger = logging.getLogger(__name__)

MAX_CV_BYTES = 10 * 1024 * 1024
# Đuôi tệp → chữ ký đầu tệp (magic bytes) hợp lệ. Kiểm cả hai để chặn tệp đổi đuôi.
CV_TYPES = {
    'pdf': (b'%PDF',),
    'docx': (b'PK\x03\x04',),
    'jpg': (b'\xff\xd8\xff',),
    'jpeg': (b'\xff\xd8\xff',),
    'png': (b'\x89PNG',),
}
MIN_FILL_SECONDS = 3          # điền form nhanh hơn mức này → coi là bot
RATE_LIMIT = (5, 10)          # tối đa 5 hồ sơ / 10 phút / IP


def clamd_scan(data, host, port, timeout=15):
    """Quét bằng clamd (giao thức INSTREAM). Trả về None nếu sạch, tên mã độc nếu phát hiện; lỗi kết nối → ném."""
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(b'zINSTREAM\0')
        for i in range(0, len(data), 64 * 1024):
            chunk = data[i:i + 64 * 1024]
            s.sendall(struct.pack('!I', len(chunk)) + chunk)
        s.sendall(struct.pack('!I', 0))
        reply = b''
        while not reply.endswith(b'\0'):
            part = s.recv(4096)
            if not part:
                break
            reply += part
    text = reply.rstrip(b'\0').decode('utf-8', 'ignore')
    if text.endswith('FOUND'):
        return text.split(':', 1)[-1].replace('FOUND', '').strip() or 'malware'
    if not text.endswith('OK'):
        raise IOError(text or 'clamd không phản hồi')
    return None


class AtsApplyController(http.Controller):

    # ---------------- tiện ích ----------------
    def _secret(self):
        return (request.env['ir.config_parameter'].sudo().get_param('database.secret') or '').encode()

    def _sign_ts(self, ts):
        return hmac.new(self._secret(), str(ts).encode(), hashlib.sha256).hexdigest()[:20]

    def _get_requisition(self, token):
        return request.env['sapiones.recruitment.requisition'].sudo().search(
            [('apply_token', '=', token)], limit=1)

    def _questions(self, req):
        sset = req.screening_set_id or request.env['sapiones.screening.set'].sudo()._get_active()
        return sset, sset.question_ids if sset else request.env['sapiones.screening.question']

    def _turnstile_keys(self):
        if not outbound_allowed(request.env, 'turnstile'):
            return False, False
        icp = request.env['ir.config_parameter'].sudo()
        return icp.get_param('sapiones_ats.turnstile_site_key'), icp.get_param('sapiones_ats.turnstile_secret')

    def _provinces(self):
        return request.env['res.country.state'].sudo().search([('country_id.code', '=', 'VN')], order='name')

    def _render_form(self, req, post=None, errors=None, src=None):
        sset, questions = self._questions(req)
        cfg = request.env['sapiones.ats.config'].sudo()._get(req.company_id)
        ts = int(time.time())
        site_key = self._turnstile_keys()[0]
        return request.render('sapiones_ats.apply_page', {
            'req': req,
            'company': req.company_id or request.env.company,
            'questions': questions,
            'stores': req._apply_stores(),
            'consent': request.env['sapiones.consent.text'].sudo()._get_active(),
            'post': post or {},
            'errors': errors or {},
            'src': src or (post or {}).get('src') or '',
            'ts': ts, 'ts_sig': self._sign_ts(ts),
            'turnstile_site_key': site_key,
            'ask_address': cfg.apply_ask_address,
            'provinces': self._provinces() if cfg.apply_ask_address != 'off' else [],
        })

    @http.route('/sapiones/vn/phuong-xa', type='http', auth='public', methods=['GET'], sitemap=False)
    def vn_wards(self, tinh=None, **kw):
        """Phường/Xã của một tỉnh (địa giới 2025) — cho ô chọn địa chỉ trên các trang công khai."""
        wards = []
        if tinh and str(tinh).isdigit():
            wards = request.env['frm.vn.ward'].sudo().search_read([('state_id', '=', int(tinh))], ['name'], order='name')
        return request.make_json_response([{'id': w['id'], 'name': w['name']} for w in wards],
                                          headers={'Cache-Control': 'public, max-age=86400'})

    # ---------------- trang ----------------
    @http.route('/ung-tuyen/<string:token>', type='http', auth='public', methods=['GET'], sitemap=False)
    def apply_form(self, token, src=None, **kw):
        req = self._get_requisition(token)
        if not req or not req.accepting:
            return request.render('sapiones_ats.apply_closed', {'req': req}, status=404 if not req else 200)
        return self._render_form(req, src=src)

    @http.route('/ung-tuyen/<string:token>/nop', type='http', auth='public', methods=['POST'], sitemap=False)
    def apply_submit(self, token, **post):
        req = self._get_requisition(token)
        if not req or not req.accepting:
            return request.render('sapiones_ats.apply_closed', {'req': req})

        ip = request.httprequest.remote_addr
        hr = request.httprequest
        ip = hr.headers.get('CF-Connecting-IP') or hr.headers.get('X-Forwarded-For', '').split(',')[0].strip() or ip
        errors = {}

        # ---- chống spam ----
        if post.get('website'):                     # honeypot: người thật không thấy ô này
            _logger.info('ATS apply: honeypot chặn IP %s', ip)
            return request.render('sapiones_ats.apply_done', {'req': req})
        try:
            ts = int(post.get('ts') or 0)
        except ValueError:
            ts = 0
        if not hmac.compare_digest(self._sign_ts(ts), post.get('ts_sig') or '') or time.time() - ts < MIN_FILL_SECONDS:
            errors['_form'] = _('Phiên điền form không hợp lệ. Vui lòng tải lại trang và thử lại.')
        Cand = request.env['sapiones.candidate'].sudo().with_context(active_test=False)
        since = fields.Datetime.now() - timedelta(minutes=RATE_LIMIT[1])
        if ip and Cand.search_count([('consent_ip', '=', ip), ('create_date', '>=', since)]) >= RATE_LIMIT[0]:
            errors['_form'] = _('Bạn đã nộp quá nhiều hồ sơ trong thời gian ngắn. Vui lòng thử lại sau ít phút.')
        site_key, secret = self._turnstile_keys()
        if site_key and secret and not errors:
            if not self._verify_turnstile(secret, post.get('cf-turnstile-response'), ip):
                errors['_form'] = _('Xác minh chống spam không thành công. Vui lòng thử lại.')

        # ---- thông tin cá nhân ----
        name = (post.get('name') or '').strip()
        phone = (post.get('phone') or '').strip()
        email = (post.get('email') or '').strip()
        if not name:
            errors['name'] = _('Vui lòng nhập họ tên.')
        if len(''.join(ch for ch in phone if ch.isdigit())) < 9:
            errors['phone'] = _('Số điện thoại chưa đúng.')
        if not email or '@' not in email or '.' not in email.split('@')[-1]:
            errors['email'] = _('Email chưa đúng.')

        # ---- nơi ở hiện tại (Tỉnh → Phường/Xã) ----
        home_state = home_ward = None
        cfg_addr = request.env['sapiones.ats.config'].sudo()._get(req.company_id).apply_ask_address
        if cfg_addr != 'off':
            st_id, wd_id = post.get('home_state') or '', post.get('home_ward') or ''
            home_state = self._provinces().filtered(lambda s: str(s.id) == st_id)[:1]
            home_ward = request.env['frm.vn.ward'].sudo().search(
                [('id', '=', int(wd_id)), ('state_id', '=', home_state.id)], limit=1) if (home_state and wd_id.isdigit()) else None
            if cfg_addr == 'required' and not home_state:
                errors['home_state'] = _('Vui lòng chọn Tỉnh / Thành phố nơi bạn đang ở.')
            elif cfg_addr == 'required' and not home_ward:
                errors['home_ward'] = _('Vui lòng chọn Phường / Xã.')

        # ---- CV ----
        cv = hr.files.get('cv')
        cv_data, cv_name = None, None
        if not cv or not cv.filename:
            errors['cv'] = _('Vui lòng tải lên CV.')
        else:
            cv_name = cv.filename
            ext = cv_name.rsplit('.', 1)[-1].lower() if '.' in cv_name else ''
            cv_data = cv.read(MAX_CV_BYTES + 1)
            if ext not in CV_TYPES:
                errors['cv'] = _('Chỉ nhận tệp PDF, DOCX, JPG hoặc PNG.')
            elif len(cv_data) > MAX_CV_BYTES:
                errors['cv'] = _('Tệp lớn hơn 10 MB.')
            elif not cv_data.startswith(CV_TYPES[ext]):
                errors['cv'] = _('Nội dung tệp không đúng định dạng %s.') % ext.upper()

        # ---- quét virus (nếu cấu hình máy chủ clamd) ----
        cfg = request.env['sapiones.ats.config'].sudo()._get(req.company_id)
        if cv_data and 'cv' not in errors and cfg.clamav_host:
            try:
                found = clamd_scan(cv_data, cfg.clamav_host, cfg.clamav_port or 3310)
                if found:
                    _logger.warning('ATS apply: CV nhiễm mã độc (%s) từ IP %s', found, ip)
                    errors['cv'] = _('Tệp có dấu hiệu chứa mã độc. Vui lòng gửi tệp khác.')
            except Exception as e:
                _logger.warning('ATS apply: không quét được virus (%s)', e)
                if cfg.clamav_fail_closed:
                    errors['cv'] = _('Hệ thống kiểm tra tệp đang bận. Vui lòng thử lại sau ít phút.')

        # ---- cửa hàng (tối đa 3, theo thứ tự ưu tiên) ----
        allowed = req._apply_stores()
        picked = []
        for k in ('store_1', 'store_2', 'store_3'):
            sid = post.get(k)
            st = allowed.filtered(lambda s: str(s.id) == sid)
            if st and st not in picked:
                picked.append(st)
        if allowed and not picked:
            errors['store_1'] = _('Vui lòng chọn ít nhất một cửa hàng muốn làm việc.')

        # ---- câu hỏi sàng lọc ----
        _sset, questions = self._questions(req)
        answers = []
        for q in questions:
            key = 'q_%s' % q.id
            raw = (post.get(key) or '').strip()
            if q.qtype == 'choice':
                opt = q.option_ids.filtered(lambda o: str(o.id) == raw)
                if not opt and q.required:
                    errors[key] = _('Vui lòng chọn một đáp án.')
                answers.append({'question': q, 'option': opt[:1] or None})
            else:
                if not raw and q.required:
                    errors[key] = _('Vui lòng trả lời câu này.')
                answers.append({'question': q, 'option': None, 'text': raw[:2000]})

        # ---- đồng ý ----
        consent = request.env['sapiones.consent.text'].sudo()._get_active()
        if not post.get('consent'):
            errors['consent'] = _('Bạn cần đồng ý để chúng tôi xử lý hồ sơ.')
        # AI và "giữ hồ sơ" là tuỳ chọn (Luật 91/2025 Đ9: tự nguyện, từng mục đích) — không chặn nộp
        consent_ai = bool(post.get('consent_ai'))
        consent_keep = bool(post.get('consent_keep'))

        if errors:
            return self._render_form(req, post=post, errors=errors)

        channel = request.env['sapiones.apply.channel'].sudo().search([('code', '=', post.get('src'))], limit=1) \
            if post.get('src') else request.env['sapiones.apply.channel']
        cand = Cand._ats_apply(
            {
                'name': name, 'phone': phone, 'email': email, 'requisition_id': req.id,
                'cv': base64.b64encode(cv_data), 'cv_filename': cv_name,
                'home_state_id': home_state.id if home_state else False,
                'home_ward_id': home_ward.id if home_ward else False,
                'consent_keep': consent_keep, 'consent_keep_asked': True,
            },
            answers, consent=consent, channel=channel or None, ip=ip,
            user_agent=hr.headers.get('User-Agent'), consent_ai=consent_ai,
        )
        if picked:
            cand._set_store_prefs(request.env['sapiones.store'].sudo().browse([s.id for s in picked]))
        _logger.info('ATS apply: hồ sơ #%s cho %s (%s)', cand.id, req.name, cand.ats_status)
        return request.render('sapiones_ats.apply_done', {'req': req, 'cand': cand})

    def _verify_turnstile(self, secret, response, ip):
        if not response:
            return False
        try:
            r = requests.post('https://challenges.cloudflare.com/turnstile/v0/siteverify', timeout=8,
                              data={'secret': secret, 'response': response, 'remoteip': ip})
            return bool(r.json().get('success'))
        except Exception as e:   # mạng lỗi → không chặn ứng viên thật, các lớp chống spam khác vẫn chạy
            _logger.warning('ATS apply: Turnstile lỗi %s — cho qua', e)
            return True
