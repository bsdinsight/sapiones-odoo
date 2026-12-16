# -*- coding: utf-8 -*-
"""Lớp gọi AI cho tuyển dụng — mọi lời gọi đi qua máy chủ Sapiones (sapiones_license._ai_*).

App KHÔNG giữ khoá nhà cung cấp AI và KHÔNG gọi thẳng nhà cung cấp. sapiones_license giữ token của workspace
(tenant_token SaaS / connect_token "Kết nối Sapiones (miễn phí)" / mã bản quyền) và gọi máy chủ; máy chủ đếm
10 ứng viên miễn phí mỗi công ty, sau đó trừ credit ở mốc ứng viên trả lời câu đầu buổi phỏng vấn AI.

Nguyên tắc (BRD FR5.6, FR5.10): AI chỉ GỢI Ý. Không tính điểm, không quyết định;
lỗi/chậm thì ném AiError để nơi gọi rơi về phương án mặc định, không chặn nghiệp vụ.

Dữ liệu gửi đi: chỉ CHỮ trích từ CV PDF/Word (không gửi tệp), ảnh CV JPG/PNG ≤ 4 MB, câu hỏi và câu trả lời
phỏng vấn. Ứng viên được định danh bằng candidate_ref = sha256(db_uuid:candidate.id), không gửi tên/liên hệ.
"""
import base64
import io
import json
import logging
import re
import zipfile

_logger = logging.getLogger(__name__)

MIN_TEXT = 120          # CV trích được ít hơn mức này → coi là bản scan/ảnh
MAX_IMAGE = 4 * 1024 * 1024
MAX_TEXT = 15000
PURPOSES = ('screen_cv', 'gen_questions', 'interview', 'score', 'review', 'onboard_summary')
# Mã lỗi của máy chủ (giao diện proxy AI, mục C)
NEED_CONNECT = ('not_connected', 'bad_token')
NEED_CREDIT = ('need_credit', 'no_credit')
TEMPORARY = ('rate_limited', 'ai_unavailable')


class AiError(Exception):
    """code: mã lỗi máy chủ (xem trên) hoặc 'unavailable' (chưa cài phần máy chủ / chưa bật)."""

    def __init__(self, message, code=None, buy_url=None, retry_after=None):
        super().__init__(message)
        self.code = code
        self.buy_url = buy_url
        self.retry_after = retry_after


# ---------------------------------------------------------------- đọc CV
def _pdf_text(data):
    try:
        try:
            from pypdf import PdfReader
        except ImportError:                           # bản Odoo cũ
            from PyPDF2 import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return '\n'.join((p.extract_text() or '') for p in reader.pages[:6])
    except Exception as e:
        _logger.info('ATS AI: không trích được chữ từ PDF (%s)', e)
        return ''


def _docx_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read('word/document.xml').decode('utf-8', 'ignore')
        xml = re.sub(r'</w:p>', '\n', xml)
        return re.sub(r'<[^>]+>', '', xml)
    except Exception as e:
        _logger.info('ATS AI: không đọc được DOCX (%s)', e)
        return ''


def cv_parts(cv_bytes, filename):
    """Trả về (text, attachment) — attachment = (media_type, base64) chỉ cho ảnh CV."""
    if not cv_bytes:
        return '', None
    ext = (filename or '').rsplit('.', 1)[-1].lower()
    if ext == 'pdf' or cv_bytes.startswith(b'%PDF'):
        # Chỉ gửi CHỮ, không gửi tệp. PDF scan (ít chữ) → coi như không đọc được, dùng câu hỏi mặc định.
        text = _pdf_text(cv_bytes)
        return (text[:MAX_TEXT], None) if len(text.strip()) >= MIN_TEXT else ('', None)
    if ext == 'docx':
        return _docx_text(cv_bytes)[:MAX_TEXT], None
    if ext in ('jpg', 'jpeg', 'png') and len(cv_bytes) <= MAX_IMAGE:
        return '', ('image/png' if ext == 'png' else 'image/jpeg', base64.b64encode(cv_bytes).decode())
    return '', None


# ---------------------------------------------------------------- gọi máy chủ Sapiones
def _lic(env):
    return env['sapiones.license'].sudo()


def ai_available(env):
    """Có gọi được AI không — KHÔNG gọi mạng (dùng ở cron, khi mở màn hình, khi hiện nút)."""
    Lic = _lic(env)
    if not hasattr(Lic, '_ai_complete'):
        return False
    if hasattr(Lic, '_ai_connected'):
        return bool(Lic._ai_connected())
    return True


def candidate_ref(candidate):
    Lic = _lic(candidate.env)
    if hasattr(Lic, '_ai_candidate_ref'):
        return Lic._ai_candidate_ref(candidate)
    import hashlib
    uuid = candidate.env['ir.config_parameter'].sudo().get_param('database.uuid', '')
    return hashlib.sha256(('%s:%s' % (uuid, candidate.id)).encode()).hexdigest()


def _wrap(e):
    """Lỗi SapionesAIError (UserError có .code) của sapiones_license → AiError."""
    if isinstance(e, AiError):
        return e
    return AiError(str(e.args[0] if getattr(e, 'args', None) else e), code=getattr(e, 'code', None),
                   buy_url=getattr(e, 'buy_url', None), retry_after=getattr(e, 'retry_after', None))


def call_ai(env, candidate, purpose, system, prompt, attachment=None, max_tokens=2000):
    """Gọi AI qua máy chủ Sapiones. attachment chỉ nhận ảnh (media_type, base64). Trả về chuỗi trả lời."""
    assert purpose in PURPOSES, purpose
    if not ai_available(env):
        raise AiError('Chưa kết nối máy chủ AI của Sapiones.', code='not_connected')
    content = [{'type': 'text', 'text': prompt}]
    if attachment:
        mtype, b64 = attachment
        if not mtype.startswith('image/'):
            raise AiError('Chỉ gửi được ảnh CV cho AI.', code='bad_request')
        content.append({'type': 'image', 'media_type': mtype, 'data': b64})
    messages = [{'role': 'user', 'content': content}]
    try:
        res = _lic(env)._ai_complete(candidate_ref(candidate), purpose, system, messages, max_tokens=max_tokens)
    except Exception as e:
        raise _wrap(e)
    return (res or {}).get('text') or ''


def start_interview(candidate):
    """Mốc tính tiền: ứng viên trả lời câu đầu buổi phỏng vấn AI. Idempotent phía máy chủ."""
    if not ai_available(candidate.env):
        raise AiError('Chưa kết nối máy chủ AI của Sapiones.', code='not_connected')
    try:
        return _lic(candidate.env)._ai_start_interview(candidate_ref(candidate)) or {}
    except Exception as e:
        raise _wrap(e)


def quota(env):
    """{free_total, free_left, credit_balance, price, buy_url, connected} — CÓ gọi mạng. Lỗi → AiError."""
    if not ai_available(env):
        raise AiError('Chưa kết nối máy chủ AI của Sapiones.', code='not_connected')
    try:
        return _lic(env)._ai_quota() or {}
    except Exception as e:
        raise _wrap(e)


def parse_json(text):
    """Lấy object JSON đầu tiên trong câu trả lời (AI hay bọc trong ```json ...```)."""
    if not text:
        raise AiError('AI không trả nội dung.')
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        raise AiError('AI trả nội dung không đúng định dạng.')
    try:
        return json.loads(text[start:end + 1])
    except ValueError as e:
        raise AiError('AI trả JSON lỗi: %s' % e)
