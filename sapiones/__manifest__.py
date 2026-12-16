{
    'name': 'Sapiones',
    'version': '19.0.1.0.2',
    'category': 'Human Resources/Recruitment',
    'summary': 'Tuyển dụng & hồ sơ nhân sự Việt Nam: yêu cầu tuyển dụng, ATS, ứng viên → nhân viên | '
               'Vietnam recruitment & HR: requisitions, ATS, candidate to employee',
    'description': """
Sapiones
========

Bộ ứng dụng tuyển dụng và hồ sơ nhân sự cho doanh nghiệp Việt Nam, chạy trên Odoo 19 Community.

* Yêu cầu tuyển dụng có duyệt, tin tuyển dụng, trang ứng tuyển.
* ATS: sàng lọc, lịch phỏng vấn, mời nhận việc, chuyển ứng viên thành nhân viên.
* Hồ sơ nhân sự Việt Nam: CCCD, MST, sổ BHXH, người phụ thuộc, địa chỉ 2 cấp Tỉnh → Phường/Xã (2025).
* Chứng chỉ nhân viên và nhắc hết hạn.

Miễn phí cho 1 quản trị và 10 nhân viên.

Tính năng trả phí (mở bằng mã bản quyền hoặc credit, không bắt buộc):

* AI sàng lọc CV và phỏng vấn: gọi qua máy chủ Sapiones, 10 ứng viên đầu miễn phí cho mỗi công ty.
* Kết nối Workday, SAP SuccessFactors, REST sang hệ thống HR khác.

Dữ liệu gửi ra ngoài: chỉ khi quản trị bật từng tính năng (kết nối sàn tuyển dụng, AI, HRIS, đăng tin
Facebook, chống bot Turnstile). Cài xong mặc định không gửi gì.

Bản đầy đủ Sapiones (tính lương, chấm công ca kíp, cơ cấu tổ chức, OKR, an toàn lao động, app di động):
https://register.sapiones.com

Phát triển bởi BSD — https://bsdinsight.com
""",
    'author': 'BSD',
    'website': 'https://sapiones.com',
    'license': 'OPL-1',
    'depends': [
        'sapiones_vn_address',
        'l10n_vn_hr',
        'sapiones_license',
        'sapiones_recruitment_vn',
        'sapiones_ats',
        'sapiones_jobboard_connector',
        'sapiones_hr_certificate',
    ],
    'data': [
        'views/upgrade_menu.xml',
    ],
    'images': ['static/description/banner.png'],
    'installable': True,
    'application': True,
}
