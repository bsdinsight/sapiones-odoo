# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class InterviewTemplate(models.Model):
    """Bộ tiêu chí phỏng vấn theo vị trí (BRD FR5.1): tiêu chí cố định, trọng số, thang 1–5 có diễn giải."""
    _name = 'sapiones.interview.template'
    _description = 'Bộ tiêu chí phỏng vấn'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Vị trí / tên bộ tiêu chí', required=True)
    criterion_ids = fields.One2many('sapiones.interview.criterion', 'template_id', string='Tiêu chí', copy=True)
    total_weight = fields.Float(string='Tổng trọng số', compute='_compute_total_weight')
    active = fields.Boolean(string='Đang dùng', default=True)

    @api.depends('criterion_ids.weight')
    def _compute_total_weight(self):
        for t in self:
            t.total_weight = sum(t.criterion_ids.mapped('weight'))

    @api.constrains('criterion_ids')
    def _check_criteria(self):
        for t in self:
            if t.criterion_ids and t.total_weight <= 0:
                raise ValidationError(_('Tổng trọng số các tiêu chí phải lớn hơn 0.'))


class InterviewCriterion(models.Model):
    _name = 'sapiones.interview.criterion'
    _description = 'Tiêu chí phỏng vấn'
    _order = 'sequence, id'

    template_id = fields.Many2one('sapiones.interview.template', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Tiêu chí', required=True)
    description = fields.Text(string='Mô tả / cần đánh giá điều gì')
    weight = fields.Float(string='Trọng số (%)', default=20.0)
    desc_1 = fields.Char(string='Mức 1')
    desc_2 = fields.Char(string='Mức 2')
    desc_3 = fields.Char(string='Mức 3')
    desc_4 = fields.Char(string='Mức 4')
    desc_5 = fields.Char(string='Mức 5')
    default_questions = fields.Text(string='Câu hỏi mặc định',
        help='Mỗi dòng một câu. Dùng khi chưa bật AI, CV không đọc được, ứng viên không đồng ý AI, hoặc AI lỗi.')

    def _default_question_list(self):
        self.ensure_one()
        return [q.strip() for q in (self.default_questions or '').splitlines() if q.strip()]
