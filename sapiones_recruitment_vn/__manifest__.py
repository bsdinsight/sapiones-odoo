{
    'name': 'Sapiones - Tuyển dụng (VN)',
    'version': '19.0.1.0.1',
    'category': 'Human Resources/Recruitment',
    'summary': 'Yêu cầu tuyển dụng + duyệt, pipeline ứng viên, chấm điểm phỏng vấn, tạo nhân viên từ ứng viên',
    'description': """
Sapiones - Tuyển dụng (bản thương mại)
======================================

* **Yêu cầu tuyển dụng** (định biên) + quy trình duyệt
* **Pipeline ứng viên** (kanban kéo-thả theo giai đoạn): Mới → Sàng lọc → Phỏng vấn
  → Đề nghị → Trúng tuyển / Từ chối
* **Chấm điểm phỏng vấn** (hội đồng): chuyên môn, giao tiếp, thái độ, phù hợp văn hóa
* **Tạo nhân viên từ ứng viên trúng tuyển** — prefill hồ sơ VN (CCCD), nối vào suite

⚠️ Module thương mại của Sapiones — License OPL-1. © BSD https://bsdinsight.com
""",
    'author': 'BSD',
    'website': 'https://bsdinsight.com',
    'license': 'OPL-1',
    'depends': ['l10n_vn_hr', 'sapiones_license'],
    'data': [
        'security/ir.model.access.csv',
        'data/recruitment_stage_data.xml',
        'views/recruitment_views.xml',
        'views/recruitment_menus.xml',
    ],
    'installable': True,
    'application': False,
}
