"""Công tắc gửi dữ liệu ra ngoài: DB đã cấu hình và đang dùng tính năng nào (khoá Meta, mã Turnstile, token sàn)
thì bật sẵn công tắc đó để không ngắt. SaaS không cần (chưa đặt = bật)."""


def migrate(cr, version):
    def param(key):
        cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", (key,))
        row = cr.fetchone()
        return row and row[0]

    if param('sapiones_license.mode') == 'saas':
        return
    on = {
        'facebook': bool(param('sapiones_ats.meta_app_id')),
        'turnstile': bool(param('sapiones_ats.turnstile_site_key')),
    }
    cr.execute("SELECT to_regclass('sapiones_jobboard_connector')")
    if cr.fetchone()[0]:
        cr.execute("SELECT 1 FROM sapiones_jobboard_connector WHERE org_token IS NOT NULL AND org_token <> '' LIMIT 1")
        on['jobboard'] = bool(cr.fetchone())
    for k, v in on.items():
        if v and param('sapiones_ats.allow_%s' % k) is None:
            cr.execute("""INSERT INTO ir_config_parameter (key, value, create_uid, write_uid, create_date, write_date)
                          VALUES (%s, '1', 1, 1, now() at time zone 'UTC', now() at time zone 'UTC')""",
                       ('sapiones_ats.allow_%s' % k,))
