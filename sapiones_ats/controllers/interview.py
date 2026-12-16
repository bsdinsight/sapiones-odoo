# -*- coding: utf-8 -*-
"""Màn phỏng vấn cho người phỏng vấn (BRD FR5.5): một màn hình, dùng tốt trên máy tính bảng/điện thoại,
tự lưu liên tục (mất mạng thì JS giữ tạm trên máy và gửi lại)."""
import base64
import json

from werkzeug.exceptions import Forbidden, NotFound

from odoo import fields, http, _
from odoo.exceptions import UserError
from odoo.http import request

CV_MIME = {'pdf': 'application/pdf', 'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
           'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png'}


class AtsInterviewController(http.Controller):

    def _get(self, iid):
        iv = request.env['sapiones.interview'].sudo().browse(iid).exists()
        if not iv:
            raise NotFound()
        user = request.env.user
        if user != iv.interviewer_id and user not in iv.candidate_id.store_id.manager_ids \
                and not user.has_group('hr.group_hr_user'):
            raise Forbidden()
        return iv

    def _ai_payload(self, iv):
        return {
            'state': iv.ai_state, 'error': iv.ai_error or '',
            'summary': iv.ai_summary or '', 'strengths': iv.ai_strengths or '',
            'weaknesses': iv.ai_weaknesses or '', 'flags': iv.ai_flags or '',
            'recommendation': iv.ai_recommendation or '',
            'recommendation_label': dict(iv._fields['ai_recommendation'].selection).get(iv.ai_recommendation, ''),
        }

    # ------------------------------------------------------------ trang
    @http.route('/phong-van/<int:iid>', type='http', auth='user', methods=['GET'], sitemap=False)
    def page(self, iid, **kw):
        iv = self._get(iid)
        cand = iv.candidate_id
        crit_questions = []
        for s in iv.score_ids:
            crit_questions.append((s, cand.question_ids.filtered(lambda q, c=s.criterion_id: q.criterion_id == c)))
        other_q = cand.question_ids.filtered(lambda q: q.criterion_id not in iv.score_ids.criterion_id)
        cfg = request.env['sapiones.ats.config']._get(cand.company_id)
        return request.render('sapiones_ats.interview_page', {
            'iv': iv, 'cand': cand, 'crit_questions': crit_questions, 'other_q': other_q,
            'reasons': request.env['sapiones.reject.reason'].sudo().search([('stage', 'in', ('interview', 'any'))]),
            'ai_ready': cfg._ai_ready(), 'ai_json': json.dumps(self._ai_payload(iv)),
            'readonly': bool(iv.decision) or iv.state == 'cancelled',
            'state_label': dict(iv._fields['state'].selection)[iv.state],
            'decision_label': dict(iv._fields['decision'].selection).get(iv.decision, ''),
            'decided_at': iv.interviewer_id._ats_fmt(iv.decided_at),
            'src_label': dict(request.env['sapiones.interview.question']._fields['source'].selection),
        })

    @http.route('/phong-van/<int:iid>/cv', type='http', auth='user', methods=['GET'], sitemap=False)
    def cv(self, iid, **kw):
        iv = self._get(iid)
        cand = iv.candidate_id
        if not cand.cv:
            raise NotFound()
        ext = (cand.cv_filename or '').rsplit('.', 1)[-1].lower()
        return request.make_response(base64.b64decode(cand.cv), headers=[
            ('Content-Type', CV_MIME.get(ext, 'application/octet-stream')),
            ('Content-Disposition', 'inline; filename="%s"' % (cand.cv_filename or 'cv').replace('"', '')),
            ('Cache-Control', 'private, no-store'),
            ('X-Content-Type-Options', 'nosniff'),
        ])

    # ------------------------------------------------------------ tự lưu
    @http.route('/phong-van/<int:iid>/luu', type='jsonrpc', auth='user', methods=['POST'])
    def save(self, iid, scores=None, questions=None, new_questions=None, notes=None, **kw):
        iv = self._get(iid)
        if iv.decision or iv.state == 'cancelled':
            return {'error': _('Buổi phỏng vấn đã kết luận/huỷ — không sửa được nữa.')}
        Score = request.env['sapiones.interview.score'].sudo()
        Q = request.env['sapiones.interview.question'].sudo()
        for s in scores or []:
            rec = Score.browse(int(s['id'])).exists()
            if rec and rec.interview_id == iv:
                rating = str(s.get('rating') or '') or False
                rec.write({'rating': rating if rating in ('1', '2', '3', '4', '5') else False,
                           'note': s.get('note') or False})
        for q in questions or []:
            rec = Q.browse(int(q['id'])).exists()
            if rec and rec.candidate_id == iv.candidate_id:
                rec.write({'name': (q.get('name') or rec.name)[:2000], 'skipped': bool(q.get('skipped')),
                           'answer_note': q.get('answer_note') or False})
        new_ids = {}
        for q in new_questions or []:
            if not (q.get('name') or '').strip():
                continue
            crit = request.env['sapiones.interview.criterion'].sudo().browse(int(q.get('criterion_id') or 0)).exists()
            rec = Q.create({'candidate_id': iv.candidate_id.id, 'criterion_id': crit.id or False,
                            'name': q['name'][:2000], 'source': 'manual', 'skipped': bool(q.get('skipped')),
                            'answer_note': q.get('answer_note') or False, 'sequence': crit.sequence or 99})
            new_ids[q['key']] = rec.id
        if notes is not None:
            iv.notes = notes or False
        return {
            'saved_at': iv.interviewer_id._ats_fmt(fields.Datetime.now(), '%H:%M:%S'),
            'overall_rating': round(iv.overall_rating, 2), 'overall_pct': round(iv.overall_pct),
            'rated_all': iv.rated_all, 'new_ids': new_ids,
        }

    # ------------------------------------------------------------ AI
    @http.route('/phong-van/<int:iid>/ai-nhan-xet', type='jsonrpc', auth='user', methods=['POST'])
    def ai_review(self, iid, **kw):
        iv = self._get(iid)
        iv.action_ai_review()
        return self._ai_payload(iv)

    @http.route('/phong-van/<int:iid>/sinh-lai-cau-hoi', type='jsonrpc', auth='user', methods=['POST'])
    def regenerate(self, iid, **kw):
        iv = self._get(iid)
        if iv.decision:
            return {'error': _('Buổi phỏng vấn đã kết luận.')}
        iv.candidate_id.action_generate_questions()
        return {'note': iv.candidate_id.ai_q_note or ''}

    # ------------------------------------------------------------ kết luận / vắng
    @http.route('/phong-van/<int:iid>/ket-luan', type='jsonrpc', auth='user', methods=['POST'])
    def decide(self, iid, decision=None, reason_id=None, note=None, **kw):
        iv = self._get(iid)
        try:
            iv.action_decide(decision, int(reason_id) if reason_id else None, note)
        except UserError as e:
            return {'error': str(e)}
        return {'ok': True}

    @http.route('/phong-van/<int:iid>/vang', type='jsonrpc', auth='user', methods=['POST'])
    def no_show(self, iid, **kw):
        iv = self._get(iid)
        try:
            iv.action_mark_no_show()
        except UserError as e:
            return {'error': str(e)}
        return {'ok': True}
