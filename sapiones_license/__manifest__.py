{
    'name': 'Sapiones - Bản quyền (License)',
    'version': '19.0.2.4.1',
    'category': 'Technical',
    'summary': 'Gói dịch vụ SaaS (đếm người quản trị + người dùng app/web, kỳ thanh toán, khoá mềm) và bản quyền cài riêng',
    'description': """
Sapiones - Gói dịch vụ và bản quyền
===================================

**Workspace SaaS** (System Parameter ``sapiones_license.mode = saas``, đặt khi tạo workspace):

* Miễn phí 1 người quản trị + 10 người dùng (app, web hoặc cổng /my); dùng đủ mọi phân hệ.
* Đếm người quản trị (nhóm quyền cấu hình / nhân sự toàn công ty) và người dùng app/web/cổng trong tháng; ghi số cao nhất
  từng tháng. Dùng vượt gói KHÔNG bị chặn: phần vượt tính vào bản kê kỳ sau.
* Đồng bộ với máy chủ BSD mỗi 6 giờ: gói đã mua, kỳ thanh toán, bản kê chưa thanh toán.
  Quá hạn 14 ngày → khoá mềm (xem, xuất được; không tạo mới).

**Bản cài riêng (on-premise)** — giữ cách cũ:

* **Miễn phí tới 20 nhân viên** đang hoạt động cho mọi tính năng paid (dùng thử
  bằng chính dữ liệu của bạn, không giới hạn thời gian).
* Vượt 20 NV → **khóa mềm** các action sinh giá trị (tính lương, kết xuất, kê khai…)
  — **dữ liệu vẫn giữ nguyên**, phân hệ Community vẫn chạy không giới hạn.
* **Mã bản quyền ký số offline** (Ed25519): mở giới hạn + entitlement theo từng app
  (HR, Kế toán, Hóa đơn điện tử, Kinh doanh…). Không cần internet — hợp on‑premise.
* Khách không thể tự tạo key (chỉ BSD giữ khóa bí mật).

⚠️ Module thương mại của Sapiones — License OPL-1. © BSD https://bsdinsight.com
""",
    'author': 'BSD',
    'website': 'https://bsdinsight.com',
    'license': 'OPL-1',
    'depends': ['hr'],
    'data': [
        'security/ir.model.access.csv',
        'data/license_data.xml',
        'data/cron_data.xml',
        'security/support_rules.xml',
        'wizard/connect_wizard_views.xml',
        'views/license_views.xml',
        'views/support_views.xml',
    ],
    'assets': {
        'web.assets_backend': ['sapiones_license/static/src/billing_banner.js'],
    },
    'installable': True,
    'application': False,
}
