from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .jobboard_connector import EMP_TYPES, LEVELS


class SapionesRequisition(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    jb_published = fields.Boolean(string='Đã đăng công khai', readonly=True, copy=False)
    jb_slug = fields.Char(string='Slug tin', readonly=True, copy=False)
    jb_last_sync = fields.Datetime(string='Đồng bộ lúc', readonly=True, copy=False)
    # Nội dung công khai (mặc định lấy từ YCTD nếu để trống)
    jb_location = fields.Char(string='Địa điểm (công khai)')
    jb_state_id = fields.Many2one('res.country.state', string='Tỉnh / TP (để lọc trên app)',
                                  domain="[('country_id.code', '=', 'VN')]")
    jb_employment_type = fields.Selection(EMP_TYPES, string='Hình thức', default='full_time')
    jb_level = fields.Selection(LEVELS, string='Cấp bậc', default='staff')
    jb_industry = fields.Char(string='Ngành (công khai)')
    jb_deadline = fields.Date(string='Hạn nộp (công khai)')
    jb_description = fields.Text(string='Mô tả công khai')
    jb_requirements = fields.Text(string='Yêu cầu công khai')
    jb_benefits = fields.Text(string='Quyền lợi công khai')

    def _jb_payload(self):
        self.ensure_one()
        to_m = lambda v: int((v or 0) / 1_000_000)   # Monetary VND -> "triệu"
        deadline = self.jb_deadline or self.date_needed
        return {
            'source_ref': str(self.id),
            'title': self.job_title,
            'description': self.jb_description or self.reason or '',
            'requirements': self.jb_requirements or '',
            'benefits': self.jb_benefits or '',
            'salary_min': to_m(self.salary_min),
            'salary_max': to_m(self.salary_max),
            'salary_negotiable': not (self.salary_min or self.salary_max),
            'location': self.jb_location or (self.jb_state_id.name or self.company_id.city or ''),
            'province_code': self.jb_state_id.code or self.company_id.state_id.code or False,
            'employment_type': self.jb_employment_type or 'full_time',
            'level': self.jb_level or 'staff',
            'industry': self.jb_industry or '',
            'deadline': deadline.isoformat() if deadline else False,
            'publish': True,
        }

    def action_jb_publish(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_('Chỉ đăng công khai Yêu cầu tuyển dụng đã được DUYỆT.'))
        if not self.job_title:
            raise UserError(_('Thiếu vị trí cần tuyển.'))
        conn = self.env['sapiones.jobboard.connector']._get()
        if not conn.org_token and not conn._can_register():
            act = conn._connect_wizard_action()
            if act:
                return act
        conn._push(self)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'title': _('Đã đăng tuyển công khai'),
                       'message': _('Tin "%s" đã lên tuyendung.sapiones.com.') % self.job_title, 'sticky': False},
        }

    def action_jb_close(self):
        self.ensure_one()
        self.env['sapiones.jobboard.connector']._get()._close(self)
        return True


class RequisitionPostedJobboard(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    @api.model
    def _posted_domain(self):
        """"Tin đăng" tính cả tin đã đẩy lên tuyendung.sapiones.com."""
        from odoo.fields import Domain
        return Domain.OR([super()._posted_domain(), [('state', '=', 'approved'), ('jb_published', '=', True)]])
