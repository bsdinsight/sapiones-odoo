"""Văn bản đồng ý AI bản 2: nêu đủ 6 việc AI làm và việc gửi tới nhà cung cấp AI ở nước ngoài.

Văn bản đã dùng không sửa được (bằng chứng đồng ý), nên tạo PHIÊN BẢN MỚI từ văn bản mẫu đang dùng và đưa vào dùng.
Chỉ làm khi văn bản đang dùng là văn bản mẫu (xmlid sapiones_ats.consent_default) và vẫn là câu chữ AI cũ của mẫu.
Doanh nghiệp đã tự soạn văn bản riêng thì giữ nguyên.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

OLD_HINT = 'nhằm gợi ý câu hỏi phỏng vấn'
AI_BODY_V2 = """<p><b>Tuỳ chọn.</b> Tôi đồng ý để Công ty dùng công cụ trí tuệ nhân tạo (AI) xử lý hồ sơ của tôi cho các việc sau:</p>
<ul>
<li>đọc CV để sàng lọc và đánh giá mức phù hợp với vị trí;</li>
<li>soạn câu hỏi phỏng vấn dựa trên CV;</li>
<li>phỏng vấn sơ bộ với tôi qua trò chuyện trực tuyến;</li>
<li>chấm điểm tham khảo và tóm tắt kết quả phỏng vấn sơ bộ;</li>
<li>nhận xét buổi phỏng vấn trực tiếp từ điểm và ghi chú của người phỏng vấn;</li>
<li>tóm tắt hồ sơ khi tôi nhận việc.</li>
</ul>
<p>Dữ liệu được xử lý gồm: chữ trong CV (hoặc ảnh CV), các câu hỏi và câu trả lời, điểm và ghi chú phỏng vấn.
Dữ liệu được gửi qua máy chủ của Sapiones (Công ty BSD, bên xử lý dữ liệu cho Công ty) tới nhà cung cấp mô hình AI
đặt ở <b>nước ngoài</b> (hiện là Anthropic, Hoa Kỳ). Hệ thống không gửi riêng họ tên hay thông tin liên hệ, nhưng
CV có thể chứa các thông tin này.</p>
<p>AI chỉ đưa ra gợi ý. Mọi quyết định tuyển dụng đều do con người đưa ra. Không đồng ý mục này thì hồ sơ vẫn
được xét bình thường, không bị bất lợi. Tôi có thể rút lại đồng ý bất cứ lúc nào bằng cách liên hệ bộ phận Nhân sự.</p>
"""


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    tpl = env.ref('sapiones_ats.consent_default', raise_if_not_found=False)
    if not tpl or tpl.state != 'active' or OLD_HINT not in (tpl.ai_body or ''):
        _logger.info('sapiones_ats: bỏ qua văn bản đồng ý AI bản 2 (không phải mẫu gốc đang dùng)')
        return
    Text = env['sapiones.consent.text']
    last = Text.search([], order='version desc', limit=1)
    new = tpl.copy({'version': (last.version or tpl.version) + 1, 'state': 'draft'})
    new.write({'ai_body': AI_BODY_V2, 'ai_required': False})
    new.action_activate()
    _logger.info('sapiones_ats: đã đưa văn bản đồng ý v%s vào dùng (v%s chuyển sang Đã thay thế)', new.version, tpl.version)
