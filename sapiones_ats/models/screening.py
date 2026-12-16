# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError



class ScreeningSet(models.Model):
    _name = 'sapiones.screening.set'
    _description = 'Bộ câu hỏi sàng lọc'
    _order = 'state, version desc, id desc'
    _inherit = ['mail.thread']

    name = fields.Char(string='Tên bộ câu hỏi', required=True, tracking=True)
    version = fields.Integer(string='Phiên bản', default=1, readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Nháp'),
        ('active', 'Đang dùng'),
        ('archived', 'Đã thay thế'),
    ], string='Trạng thái', default='draft', tracking=True, copy=False, readonly=True)
    parent_id = fields.Many2one('sapiones.screening.set', string='Tạo từ phiên bản', readonly=True, copy=False)
    question_ids = fields.One2many('sapiones.screening.question', 'set_id', string='Câu hỏi', copy=True)
    pass_threshold = fields.Float(string='Ngưỡng đậu (%)', default=60.0, tracking=True,
        help='Tỷ lệ điểm đạt được trên điểm tối đa. Từ ngưỡng này trở lên → đậu sàng lọc.')
    review_band = fields.Float(string='Dải "HR xem lại" (%)', default=10.0, tracking=True,
        help='Ứng viên dưới ngưỡng không quá bấy nhiêu điểm % → chuyển "Chờ HR xem xét" thay vì trượt ngay. '
             '0 = tắt.')
    rejection_delay_hours = fields.Integer(string='Gửi email từ chối sau (giờ)', default=24, tracking=True,
        help='Trong khoảng này HR vẫn lật được kết quả trước khi email từ chối được gửi.')
    max_score = fields.Float(string='Điểm tối đa', compute='_compute_max_score')
    candidate_count = fields.Integer(string='Số hồ sơ đã trả lời', compute='_compute_candidate_count')

    @api.depends('name', 'version')
    def _compute_display_name(self):
        for s in self:
            s.display_name = '%s (v%s)' % (s.name or '', s.version)

    @api.depends('question_ids.option_ids.score', 'question_ids.qtype')
    def _compute_max_score(self):
        for s in self:
            s.max_score = sum(max(q.option_ids.mapped('score') or [0.0])
                              for q in s.question_ids if q.qtype == 'choice')

    def _compute_candidate_count(self):
        data = self.env['sapiones.candidate'].with_context(active_test=False)._read_group(
            [('screening_set_id', 'in', self.ids)], ['screening_set_id'], ['__count'])
        counts = {s.id: c for s, c in data}
        for s in self:
            s.candidate_count = counts.get(s.id, 0)

    @api.constrains('pass_threshold', 'review_band')
    def _check_threshold(self):
        for s in self:
            if not 0 <= s.pass_threshold <= 100 or not 0 <= s.review_band <= 100:
                raise ValidationError(_('Ngưỡng đậu và dải xem lại phải trong khoảng 0–100%.'))

    # ---------- vòng đời phiên bản ----------
    @api.model
    def _get_active(self):
        return self.search([('state', '=', 'active')], limit=1)

    def action_activate(self):
        self.ensure_one()
        if not self.question_ids:
            raise UserError(_('Bộ câu hỏi chưa có câu nào.'))
        for q in self.question_ids.filtered(lambda q: q.qtype == 'choice' and not q.option_ids):
            raise UserError(_('Câu "%s" là câu chọn đáp án nhưng chưa có đáp án.') % q.name)
        self.search([('state', '=', 'active'), ('id', '!=', self.id)]).write({'state': 'archived'})
        self.state = 'active'
        return True

    def action_new_version(self):
        self.ensure_one()
        last = self.search([('name', '=', self.name)], order='version desc', limit=1)
        new = self.copy({'version': (last.version or self.version) + 1, 'parent_id': self.id, 'state': 'draft'})
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id,
            'view_mode': 'form', 'target': 'current',
        }

    def action_view_candidates(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Hồ sơ đã trả lời'),
            'res_model': 'sapiones.candidate', 'view_mode': 'list,form',
            'domain': [('screening_set_id', '=', self.id)],
        }

    def unlink(self):
        if any(s.state != 'draft' or s.candidate_count for s in self):
            raise UserError(_('Chỉ xoá được bộ câu hỏi nháp chưa có ứng viên trả lời. '
                              'Bộ câu hỏi đã dùng phải giữ lại để đối chiếu.'))
        return super().unlink()

    # ---------- chấm điểm ----------
    def _evaluate(self, answers):
        """answers: list dict {question, option, text}. Trả về dict kết quả sàng lọc."""
        self.ensure_one()
        score, knock = 0.0, []
        for a in answers:
            opt = a.get('option')
            if opt:
                score += opt.score
                if opt.knockout:
                    knock.append('%s → %s' % (a['question'].name, opt.name))
        max_score = self.max_score
        pct = (score / max_score * 100.0) if max_score else 100.0
        if knock:
            result, reason = 'fail', _('Câu loại trực tiếp: %s') % '; '.join(knock)
        elif pct >= self.pass_threshold:
            result, reason = 'pass', _('Đạt %(p).0f%% (ngưỡng %(t).0f%%)', p=pct, t=self.pass_threshold)
        elif self.review_band and pct >= self.pass_threshold - self.review_band:
            result, reason = 'review', _('Đạt %(p).0f%%, sát ngưỡng %(t).0f%% → cần HR xem lại',
                                         p=pct, t=self.pass_threshold)
        else:
            result, reason = 'fail', _('Đạt %(p).0f%%, dưới ngưỡng %(t).0f%%', p=pct, t=self.pass_threshold)
        return {'score': score, 'max': max_score, 'pct': pct, 'result': result, 'reason': reason,
                'knockout': bool(knock)}


class ScreeningQuestion(models.Model):
    _name = 'sapiones.screening.question'
    _description = 'Câu hỏi sàng lọc'
    _order = 'sequence, id'

    set_id = fields.Many2one('sapiones.screening.set', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Câu hỏi', required=True)
    help_text = fields.Char(string='Gợi ý cho ứng viên')
    qtype = fields.Selection([
        ('choice', 'Chọn một đáp án (có chấm điểm)'),
        ('text', 'Trả lời tự do (không chấm điểm)'),
    ], string='Loại', default='choice', required=True)
    required = fields.Boolean(string='Bắt buộc', default=True)
    option_ids = fields.One2many('sapiones.screening.option', 'question_id', string='Đáp án', copy=True)
    is_knockout = fields.Boolean(string='Có đáp án loại', compute='_compute_is_knockout')

    @api.depends('option_ids.knockout')
    def _compute_is_knockout(self):
        for q in self:
            q.is_knockout = any(q.option_ids.mapped('knockout'))

    def _check_editable(self):
        for q in self:
            if q.set_id.state != 'draft':
                raise UserError(_(
                    'Bộ câu hỏi "%s" đã đưa vào dùng nên không sửa trực tiếp được (để giữ đúng câu trả lời '
                    'của ứng viên đã nộp). Bấm "Tạo phiên bản mới" để chỉnh.', q.set_id.display_name))

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        recs._check_editable()
        return recs

    def write(self, vals):
        self._check_editable()
        return super().write(vals)

    def unlink(self):
        self._check_editable()
        return super().unlink()


class ScreeningOption(models.Model):
    _name = 'sapiones.screening.option'
    _description = 'Đáp án câu hỏi sàng lọc'
    _order = 'sequence, id'

    question_id = fields.Many2one('sapiones.screening.question', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Đáp án', required=True)
    score = fields.Float(string='Điểm', default=0.0)
    knockout = fields.Boolean(string='Chọn là loại',
        help='Ứng viên chọn đáp án này sẽ trượt sàng lọc ngay, bất kể tổng điểm.')

    def _check_editable(self):
        self.question_id._check_editable()

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        recs._check_editable()
        return recs

    def write(self, vals):
        self._check_editable()
        return super().write(vals)

    def unlink(self):
        self._check_editable()
        return super().unlink()


class ScreeningAnswer(models.Model):
    _name = 'sapiones.screening.answer'
    _description = 'Câu trả lời sàng lọc của ứng viên'
    _order = 'sequence, id'

    candidate_id = fields.Many2one('sapiones.candidate', string='Ứng viên', required=True, ondelete='cascade', index=True)
    question_id = fields.Many2one('sapiones.screening.question', string='Câu hỏi', required=True, ondelete='restrict')
    sequence = fields.Integer(related='question_id.sequence', store=True)
    option_id = fields.Many2one('sapiones.screening.option', string='Đáp án', ondelete='restrict')
    value_text = fields.Text(string='Trả lời')
    score = fields.Float(string='Điểm')
    knockout = fields.Boolean(string='Đáp án loại')
