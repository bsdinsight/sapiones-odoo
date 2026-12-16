{
    'name': 'Sapiones - Hồ sơ nhân sự Việt Nam',
    'version': '19.0.1.2.6',
    'category': 'Human Resources/Employees',
    'summary': 'Hồ sơ nhân sự Việt Nam: CCCD, MST, sổ BHXH, người phụ thuộc, địa chỉ 2 cấp | '
               'Vietnam HR localization: ID card, PIT code, social insurance, dependants',
    'description': """
Sapiones - Hồ sơ nhân sự Việt Nam
=================================

Bổ sung các thông tin nhân sự đặc thù Việt Nam vào hồ sơ nhân viên:

* Giấy tờ tùy thân: số CCCD (12 số) / CMND (9 số), ngày cấp, nơi cấp
* Mã số thuế thu nhập cá nhân (MST)
* Số sổ Bảo hiểm xã hội (BHXH)
* Quê quán, dân tộc, tôn giáo
* Quản lý **người phụ thuộc** phục vụ giảm trừ gia cảnh (thuế TNCN)

Đây là module nền (mã nguồn mở, miễn phí) — làm cơ sở dữ liệu cho các
module thương mại như tính lương (Payroll VN).

Phát triển bởi BSD — https://bsdinsight.com
""",
    'author': 'BSD',
    'website': 'https://bsdinsight.com',
    'license': 'LGPL-3',
    'depends': ['hr', 'sapiones_vn_address'],
    'data': [
        'security/ir.model.access.csv',
        'data/foreign_data.xml',
        'data/contract_type_data.xml',
        'views/hr_employee_dependent_views.xml',
        'views/hr_employee_views.xml',
    ],
    'installable': True,
    'application': False,
}
