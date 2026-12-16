# -*- coding: utf-8 -*-
from odoo import fields, models


class ApplyChannel(models.Model):
    """Kênh nhận hồ sơ — mỗi kênh có link ứng tuyển riêng (?src=<code>) để đo nguồn."""
    _name = 'sapiones.apply.channel'
    _description = 'Kênh ứng tuyển'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Kênh', required=True, translate=True)
    code = fields.Char(string='Mã trên link', required=True,
        help='Chữ thường, không dấu, không khoảng trắng — xuất hiện ở link ứng tuyển dạng ?src=<mã>.')
    source = fields.Selection(selection=lambda self: self.env['sapiones.candidate']._fields['source'].selection,
        string='Nhóm nguồn', default='other')
    active = fields.Boolean(string='Đang dùng', default=True)

    _code_uniq = models.Constraint('unique(code)', 'Mã kênh đã tồn tại.')


class RejectReason(models.Model):
    _name = 'sapiones.reject.reason'
    _description = 'Lý do loại ứng viên'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    name = fields.Char(string='Lý do', required=True, translate=True)
    stage = fields.Selection([
        ('screening', 'Sàng lọc'),
        ('interview', 'Phỏng vấn'),
        ('any', 'Mọi bước'),
    ], string='Dùng ở bước', default='any', required=True)
    active = fields.Boolean(string='Đang dùng', default=True)
