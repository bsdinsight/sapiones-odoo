from odoo import api, fields, models, _
from odoo.exceptions import UserError


class SapionesRecruitmentStage(models.Model):
    _name = 'sapiones.recruitment.stage'
    _description = 'Giai đoạn tuyển dụng'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    is_hired = fields.Boolean(string='Trúng tuyển', help='Đánh dấu giai đoạn ứng viên được nhận.')
    is_refused = fields.Boolean(string='Từ chối')
    fold = fields.Boolean(string='Thu gọn trên kanban')


class SapionesRequisition(models.Model):
    _name = 'sapiones.recruitment.requisition'
    _description = 'Yêu cầu tuyển dụng'
    _order = 'date_request desc, id desc'
    _inherit = ['mail.thread']

    name = fields.Char(string='Mã/Tiêu đề', compute='_compute_name', store=True)
    job_title = fields.Char(string='Vị trí cần tuyển', required=True, tracking=True)
    department_id = fields.Many2one('hr.department', string='Phòng ban')
    headcount = fields.Integer(string='Số lượng', default=1)
    reason = fields.Text(string='Lý do / Mô tả')
    salary_min = fields.Monetary(string='Lương từ')
    salary_max = fields.Monetary(string='Lương đến')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    requested_by = fields.Many2one('res.users', string='Người yêu cầu', default=lambda self: self.env.user)
    date_request = fields.Date(string='Ngày yêu cầu', default=fields.Date.context_today)
    date_needed = fields.Date(string='Cần trước ngày')
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    state = fields.Selection([
        ('draft', 'Nháp'),
        ('submitted', 'Chờ duyệt'),
        ('approved', 'Đã duyệt'),
        ('rejected', 'Từ chối'),
        ('closed', 'Đã đóng'),
    ], string='Trạng thái', default='draft', tracking=True)
    candidate_ids = fields.One2many('sapiones.candidate', 'requisition_id', string='Ứng viên')
    candidate_count = fields.Integer(string='Số ứng viên', compute='_compute_candidate_count')

    @api.depends('job_title', 'department_id')
    def _compute_name(self):
        for r in self:
            dept = r.department_id.name and (' - ' + r.department_id.name) or ''
            r.name = _('YCTD: %(j)s%(d)s', j=r.job_title or '?', d=dept)

    def _compute_candidate_count(self):
        for r in self:
            r.candidate_count = len(r.candidate_ids)

    def action_submit(self):
        self.write({'state': 'submitted'})

    def action_approve(self):
        self.write({'state': 'approved'})

    def action_reject(self):
        self.write({'state': 'rejected'})

    def action_close(self):
        self.write({'state': 'closed'})

    def action_draft(self):
        self.write({'state': 'draft'})

    def action_view_candidates(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Ứng viên'),
            'res_model': 'sapiones.candidate', 'view_mode': 'kanban,list,form',
            'domain': [('requisition_id', '=', self.id)],
            'context': {'default_requisition_id': self.id},
        }


class SapionesCandidate(models.Model):
    _name = 'sapiones.candidate'
    _description = 'Ứng viên'
    _order = 'priority desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='Họ và tên', required=True, tracking=True)
    email = fields.Char(string='Email')
    phone = fields.Char(string='Điện thoại')
    vn_id_card = fields.Char(string='Số CCCD/CMND')
    source = fields.Selection([
        ('website', 'Website'),
        ('referral', 'Giới thiệu'),
        ('jobboard', 'Trang tuyển dụng'),
        ('social', 'Mạng xã hội'),
        ('agency', 'Đơn vị tuyển dụng'),
        ('other', 'Khác'),
    ], string='Nguồn', default='website')
    requisition_id = fields.Many2one('sapiones.recruitment.requisition', string='Yêu cầu tuyển dụng')
    job_title = fields.Char(string='Vị trí ứng tuyển', related='requisition_id.job_title', store=True, readonly=False)
    department_id = fields.Many2one('hr.department', related='requisition_id.department_id', store=True)
    expected_salary = fields.Monetary(string='Lương kỳ vọng')
    proposed_salary = fields.Monetary(string='Lương đề nghị')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    stage_id = fields.Many2one('sapiones.recruitment.stage', string='Giai đoạn',
        default=lambda self: self.env['sapiones.recruitment.stage'].search([], order='sequence', limit=1),
        group_expand='_read_group_stage_ids', tracking=True)
    priority = fields.Selection([('0', 'Bình thường'), ('1', 'Tốt'), ('2', 'Rất tốt'), ('3', 'Xuất sắc')],
        string='Đánh giá', default='0')
    color = fields.Integer()
    evaluation_ids = fields.One2many('sapiones.interview.evaluation', 'candidate_id', string='Đánh giá phỏng vấn')
    eval_count = fields.Integer(compute='_compute_eval_count')
    avg_score = fields.Float(string='Điểm TB', compute='_compute_avg_score', store=True)
    note = fields.Html(string='Ghi chú')
    cv = fields.Binary(string='Hồ sơ / CV')
    cv_filename = fields.Char()
    employee_id = fields.Many2one('hr.employee', string='Nhân viên đã tạo', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)
    active = fields.Boolean(default=True)

    @api.model
    def _read_group_stage_ids(self, stages, domain):
        return stages.search([], order='sequence')

    @api.depends('evaluation_ids')
    def _compute_eval_count(self):
        for c in self:
            c.eval_count = len(c.evaluation_ids)

    @api.depends('evaluation_ids.overall')
    def _compute_avg_score(self):
        for c in self:
            evals = c.evaluation_ids
            c.avg_score = sum(evals.mapped('overall')) / len(evals) if evals else 0.0

    def action_create_employee(self):
        self.ensure_one()
        self.env['sapiones.license'].check_app('hr')
        if self.employee_id:
            return self._open_employee()
        emp = self.env['hr.employee'].create({
            'name': self.name,
            'work_email': self.email or False,
            'vn_id_card': self.vn_id_card or False,
            'mobile_phone': self.phone or False,
            'department_id': self.department_id.id or False,
            'job_title': self.job_title or False,
            'company_id': (self.company_id or self.env.company).id,
        })
        self.employee_id = emp.id
        hired = self.env['sapiones.recruitment.stage'].search([('is_hired', '=', True)], limit=1)
        if hired:
            self.stage_id = hired.id
        self.message_post(body=_('Đã tạo nhân viên từ ứng viên: %s') % self.name)
        return self._open_employee()

    def _open_employee(self):
        return {
            'type': 'ir.actions.act_window', 'res_model': 'hr.employee',
            'res_id': self.employee_id.id, 'view_mode': 'form', 'target': 'current',
        }


class SapionesInterviewEvaluation(models.Model):
    _name = 'sapiones.interview.evaluation'
    _description = 'Đánh giá phỏng vấn'
    _order = 'date desc, id desc'

    candidate_id = fields.Many2one('sapiones.candidate', required=True, ondelete='cascade', index=True)
    interviewer_id = fields.Many2one('res.users', string='Người phỏng vấn', default=lambda self: self.env.user)
    date = fields.Date(default=fields.Date.context_today)
    score_technical = fields.Float(string='Chuyên môn (0-10)')
    score_communication = fields.Float(string='Giao tiếp (0-10)')
    score_attitude = fields.Float(string='Thái độ (0-10)')
    score_fit = fields.Float(string='Phù hợp VH (0-10)')
    overall = fields.Float(string='Điểm tổng', compute='_compute_overall', store=True)
    recommendation = fields.Selection([
        ('hire', 'Nên tuyển'),
        ('hold', 'Cân nhắc'),
        ('reject', 'Không tuyển'),
    ], string='Đề xuất', default='hold')
    comment = fields.Text(string='Nhận xét')

    @api.depends('score_technical', 'score_communication', 'score_attitude', 'score_fit')
    def _compute_overall(self):
        for e in self:
            e.overall = (e.score_technical + e.score_communication + e.score_attitude + e.score_fit) / 4.0
