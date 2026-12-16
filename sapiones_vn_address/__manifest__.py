{
    'name': 'Sapiones - Địa giới hành chính Việt Nam 2025',
    'version': '19.0.1.2.1',
    'category': 'Localization',
    'summary': 'Địa chỉ Việt Nam 2 cấp Tỉnh/TP → Phường/Xã (cải cách 2025) trên đối tác | '
               'Vietnam 2-level addresses (2025 reform) on contacts',
    'description': """
Sapiones - Địa giới hành chính Việt Nam 2025
============================================

Bố cục địa chỉ Việt Nam theo cải cách hành chính 2025 (34 tỉnh/thành, bỏ cấp huyện):
Quốc gia (mặc định Việt Nam) → Tỉnh/Thành phố → Phường/Xã → Số nhà, đường.

* Tỉnh/Thành phố: ``res.country.state`` có sẵn trong Odoo 19.
* Phường/Xã: danh mục dùng chung ``frm.vn.ward`` (3321 đơn vị) của module ``bsd_vn_address``.
* Đối tác mặc định quốc gia Việt Nam; Phường/Xã lọc theo Tỉnh đã chọn.

Phát triển bởi BSD — https://bsdinsight.com
""",
    'author': 'BSD',
    'website': 'https://bsdinsight.com',
    'license': 'LGPL-3',
    'depends': ['base', 'bsd_vn_address'],
    'data': [
        'views/res_partner_views.xml',
    ],
    'installable': True,
    'application': False,
}
