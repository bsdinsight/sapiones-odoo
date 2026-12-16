"""Ẩn danh đầy đủ ứng viên (quyền xoá dữ liệu, hết hạn lưu): ngoài các trường trên hồ sơ (candidate.py) còn
xoá bản ghi phỏng vấn AI, ghi chú/điểm buổi phỏng vấn, câu hỏi theo CV, nhận xét AI, lịch sử trao đổi
(chatter, email đã gửi, tệp đính kèm) và việc cần làm gắn với ứng viên."""
from odoo import models

TEXT = {
    'sapiones.candidate': ('reject_note', 'ai_cv_summary', 'ai_q_note', 'cand_response_note', 'cand_proposed_slots'),
    'sapiones.ai.prescreen': ('summary', 'strengths', 'concerns', 'flags', 'plan', 'consent_ip', 'ai_error',
                              'reschedule_note', 'reschedule_decline_reason'),
    'sapiones.ai.prescreen.score': ('evidence', 'note', 'comment'),
    'sapiones.interview': ('notes', 'location', 'ai_summary', 'ai_strengths', 'ai_weaknesses', 'ai_flags',
                           'ai_error', 'decision_note', 'cand_response_note', 'cand_proposed_slots'),
    'sapiones.interview.score': ('note',),
}


def _blank(recs):
    vals = {f: False for f in TEXT.get(recs._name, ()) if f in recs._fields and recs._fields[f].store}
    if recs and vals:
        recs.write(vals)


class CandidateAnonymize(models.Model):
    _inherit = 'sapiones.candidate'

    def _anonymize_related(self):
        env = self.env(su=True)
        for c in self.with_env(env).with_context(active_test=False, ats_force=True, tracking_disable=True,
                                                   mail_notrack=True):
            pre = env['sapiones.ai.prescreen'].with_context(active_test=False).search([('candidate_id', '=', c.id)])
            pre.message_ids.unlink()
            if 'slot_ids' in pre._fields:
                pre.slot_ids.unlink()
            _blank(pre.score_ids)
            _blank(pre)
            ivs = env['sapiones.interview'].with_context(active_test=False).search([('candidate_id', '=', c.id)])
            _blank(ivs.score_ids)
            _blank(ivs)
            c.question_ids.unlink()
            _blank(c)
            # Lịch sử trao đổi: tin nhắn, email đã gửi, tệp đính kèm, việc cần làm.
            targets = [('sapiones.candidate', [c.id]), ('sapiones.interview', ivs.ids)]
            for model, ids in targets:
                if not ids:
                    continue
                dom = [('model', '=', model), ('res_id', 'in', ids)]
                env['mail.mail'].search(dom).unlink()
                env['mail.message'].search(dom).unlink()
                env['ir.attachment'].search([('res_model', '=', model), ('res_id', 'in', ids)]).unlink()
                env['mail.activity'].search([('res_model', '=', model), ('res_id', 'in', ids)]).unlink()

    def _anonymize(self):
        self._anonymize_related()
        return super()._anonymize()
