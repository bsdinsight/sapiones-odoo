{
    'name': 'Sapiones — Kết nối Trang tuyển dụng',
    'version': '19.0.1.3.0',
    'category': 'Human Resources/Recruitment',
    'summary': 'Đăng tin tuyển dụng lên tuyendung.sapiones.com + tự kéo hồ sơ ứng viên về',
    'description': "Connector on-prem: từ Yêu cầu tuyển dụng đã duyệt, đăng tin công khai lên "
                   "job board trung tâm (tuyendung.sapiones.com) qua REST; cron kéo hồ sơ ứng viên "
                   "về tạo sapiones.candidate. Xác thực bằng bản quyền Sapiones (Ed25519) → org-token.",
    'author': 'BSD',
    'website': 'https://sapiones.com',
    'license': 'OPL-1',
    'depends': ['sapiones_recruitment_vn', 'sapiones_license', 'sapiones_ats'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'security/ir.model.access.csv',
        'data/jobboard_cron.xml',
        'views/jobboard_connector_views.xml',
        'views/recruitment_requisition_views.xml',
    ],
    'installable': True,
}
