# -*- coding: utf-8 -*-


def backfill_passed_date(env):
    """Ứng viên đã đậu (đang Đậu PV / Chờ nhận việc) mà chưa có ngày đậu → lấy thời điểm vào "Đậu phỏng vấn"
    trong nhật ký trạng thái."""
    env.cr.execute("""
        UPDATE sapiones_candidate c SET passed_date = (l.create_date AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
        FROM (SELECT candidate_id, MAX(create_date) AS create_date FROM sapiones_candidate_status_log
              WHERE to_status = 'interview_passed' GROUP BY candidate_id) l
        WHERE l.candidate_id = c.id AND c.passed_date IS NULL
          AND c.ats_status IN ('interview_passed', 'wait_onboard')""")


def post_init_hook(env):
    """Gán trạng thái ATS cho ứng viên có sẵn (cài lên tenant đang dùng).

    Ứng viên cũ không có lịch sử trạng thái → suy ra từ giai đoạn kanban cũ:
    giai đoạn "Trúng tuyển" → Đậu phỏng vấn, "Từ chối" → Trượt phỏng vấn,
    còn lại → Đã nộp hồ sơ (HR tự đẩy tiếp).
    """
    # Khi thêm cột, Odoo gán MỘT giá trị mặc định cho mọi dòng cũ → sinh lại link riêng cho từng yêu cầu.
    env['sapiones.recruitment.requisition'].with_context(active_test=False).search([]).action_regenerate_token()

    Cand = env['sapiones.candidate'].with_context(active_test=False, ats_force=True)
    for cand in Cand.search([]):
        if cand.stage_id.is_hired:
            status = 'interview_passed'
        elif cand.stage_id.is_refused:
            status = 'interview_failed'
        else:
            status = 'submitted'
        if cand.ats_status != status:
            cand.write({'ats_status': status})
    backfill_passed_date(env)
