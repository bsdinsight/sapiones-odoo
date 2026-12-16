# -*- coding: utf-8 -*-
{
    'name': 'Sapiones - Tuyển dụng nâng cao (ATS)',
    'version': '19.0.1.14.1',
    'category': 'Human Resources/Recruitment',
    'summary': 'Form ứng tuyển trên điện thoại, câu hỏi sàng lọc chấm điểm, máy trạng thái ứng viên, '
               'đồng ý xử lý dữ liệu cá nhân (Luật 91/2025), email tự động',
    'description': """
Sapiones - Tuyển dụng nâng cao (ATS)
====================================

* **Form ứng tuyển công khai** ưu tiên điện thoại, link riêng theo từng kênh (Facebook, Zalo, TopCV...)
* **Bộ câu hỏi sàng lọc có phiên bản**: chấm điểm, câu loại trực tiếp, ngưỡng đậu, dải "HR xem lại"
* **Máy trạng thái 11 bước**: chỉ chuyển theo đường hợp lệ, lưu thời điểm + người thực hiện
* **Đồng ý xử lý dữ liệu cá nhân** có phiên bản (Luật 91/2025/QH15 + NĐ 356/2025), đồng ý riêng cho AI đọc CV
* **Thời hạn lưu**: tự ẩn danh dữ liệu ứng viên không trúng tuyển khi hết hạn
* **Email tự động**: xác nhận nộp hồ sơ, từ chối gửi trễ (HR được lật kết quả trước khi gửi), tạm dừng
* **Phát hiện hồ sơ trùng** theo số điện thoại / email
* **Lịch phỏng vấn**: người phỏng vấn khai lịch rảnh theo tuần + ngoại lệ, xếp lịch từng người hoặc theo nhóm,
  thư mời / đổi lịch / huỷ / nhắc lịch, đánh dấu vắng, cảnh báo chưa khai lịch / chờ xếp lịch quá hạn
* **Phỏng vấn**: bộ tiêu chí theo vị trí (trọng số, thang 1–5 có diễn giải), màn phỏng vấn trên máy tính bảng
  tự lưu liên tục (mất mạng vẫn giữ), điểm tổng theo trọng số, kết luận Đậu/Trượt (Trượt bắt buộc lý do)
* **AI hỗ trợ (tuỳ chọn)**: đọc CV sinh câu hỏi theo tiêu chí, danh mục chủ đề cấm, AI nhận xét trước khi kết luận
  — chỉ tham khảo; AI lỗi không chặn phỏng vấn
* **Vùng → Cửa hàng**: HR thấy theo vùng được giao, cửa hàng trưởng chỉ thấy cửa hàng mình; ứng viên chọn tối đa
  3 cửa hàng; HR chuyển ứng viên giữa cửa hàng (giữ trọn lịch sử)
* **Mời nhận việc**: đặt ngày nhận việc (lẻ/hàng loạt), link bảo mật có hạn, ứng viên đồng ý/từ chối + tự nhập
  thông tin; trường nhạy cảm mã hoá khi lưu, che khi hiển thị; tự che sau khi đồng bộ
* **Kết nối hệ thống HR theo danh mục**: Workday (Web Services · Hire_Employee), SAP SuccessFactors (OData upsert,
  OAuth SAML Bearer), REST/Webhook chung cho HRM có API, hoặc chỉ xuất tệp — mỗi công ty một kết nối; bảng ánh xạ
  mã (yêu cầu → cửa hàng → vùng → mặc định) và ánh xạ trường; kiểm tra kết nối, xem trước nội dung gửi
* **Địa chỉ Việt Nam 2 cấp (2025)**: cửa hàng, nơi ở ứng viên (hỏi trên form ứng tuyển, gợi ý cửa hàng cùng tỉnh),
  địa chỉ thường trú khi nhận việc — chọn Tỉnh/TP → Phường/Xã theo địa giới dùng chung bsd_vn_address
* **Nhiều fanpage tuyển dụng**: trang chung của công ty + trang riêng từng người tuyển dụng, gắn bằng Đăng nhập Facebook,
  gợi ý trang theo vùng / cửa hàng, mỗi trang một mã nguồn ứng viên riêng
* **Đồng bộ hệ thống HR**: chạy nền có tiến độ, kiểm trường bắt buộc, không tạo trùng, thử lại,
  "cần đồng bộ lại" khi sửa sau đồng bộ, tệp xuất dự phòng
* **Dữ liệu hàng loạt**: nhập Excel theo mẫu (xem trước, lỗi theo dòng, tệp lỗi), xuất có ghi nhật ký,
  cập nhật hàng loạt có xác nhận số lượng
* **Báo cáo**: phễu theo trạng thái, tỷ lệ & lý do đậu/trượt, thời gian từng bước, chỉ tiêu tháng, khớp AI–quyết định
* **Quản trị**: tài khoản (tạo, khoá, đặt lại mật khẩu, tài khoản lâu không dùng), nhật ký kiểm tra
* **Phỏng vấn sơ bộ với AI (tuỳ chọn)**: ứng viên trả lời bằng tin nhắn trên điện thoại, AI hỏi thêm khi
  câu trả lời chung chung, tóm tắt + chấm sơ bộ theo tiêu chí — chỉ tham khảo, không tự loại ứng viên
* **Chống spam**: kiểm tra loại & dung lượng tệp CV, honeypot, giới hạn theo IP, Cloudflare Turnstile, quét virus ClamAV (tuỳ chọn)

⚠️ Module thương mại của Sapiones — License OPL-1. © BSD https://bsdinsight.com
""",
    'author': 'BSD',
    'website': 'https://sapiones.com',
    'license': 'OPL-1',
    'depends': ['sapiones_recruitment_vn', 'mail', 'bsd_vn_address'],
    'data': [
        'security/ats_security.xml',
        'security/ir.model.access.csv',
        'data/apply_channel_data.xml',
        'data/reject_reason_data.xml',
        'data/consent_data.xml',
        'data/screening_data.xml',
        'data/mail_template_data.xml',
        'data/cron_data.xml',
        'data/interview_template_data.xml',
        'data/interview_mail_data.xml',
        'data/interview_cron_data.xml',
        'data/onboard_data.xml',
        'wizard/reject_wizard_views.xml',
        'wizard/ai_charge_wizard_views.xml',
        'views/screening_views.xml',
        'views/consent_views.xml',
        'views/candidate_views.xml',
        'views/requisition_views.xml',
        'views/apply_templates.xml',
        'views/interview_views.xml',
        'views/candidate_interview_views.xml',
        'views/interview_page_templates.xml',
        'views/offer_templates.xml',
        'views/c_views.xml',
        'views/report_views.xml',
        'data/prescreen_data.xml',
        'views/prescreen_templates.xml',
        'views/prescreen_views.xml',
        'views/prescreen_schedule_views.xml',
        'views/hris_connector_views.xml',
        'views/vn_address_views.xml',
        'views/menus.xml',
        'views/cv_import_views.xml',
        'views/cv_import_templates.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
