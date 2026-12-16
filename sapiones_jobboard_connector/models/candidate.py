from odoo import fields, models


class SapionesCandidate(models.Model):
    _inherit = 'sapiones.candidate'

    jb_application_id = fields.Integer(string='Mã hồ sơ Job Board', index=True, copy=False, readonly=True,
                                       help='ID hồ sơ trên tuyendung.sapiones.com — dùng để chống trùng khi kéo về.')
    jb_birth_date = fields.Date(string='Ngày sinh (từ app)', readonly=True, copy=False)
    jb_gender = fields.Selection([('male', 'Nam'), ('female', 'Nữ'), ('other', 'Khác')], string='Giới tính (từ app)',
                                 readonly=True, copy=False)
    jb_street = fields.Char(string='Số nhà, đường (từ app)', readonly=True, copy=False)
    jb_consent_version = fields.Char(string='Phiên bản đồng ý trên sàn', readonly=True, copy=False)
    jb_consent_text = fields.Text(string='Nguyên văn đồng ý trên sàn', readonly=True, copy=False)
    jb_experience = fields.Text(string='Kinh nghiệm (từ app)', readonly=True, copy=False)
