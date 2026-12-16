"""19.0.1.7.1 — Chủ đề cấm hỏi: chuyển dạng "mỗi dòng một chủ đề" sang một dòng phân cách dấu phẩy (gọn trên màn cấu hình)."""
import re


def migrate(cr, version):
    cr.execute("SELECT id, prohibited_topics FROM sapiones_ats_config WHERE prohibited_topics LIKE %s", ('%\n%',))
    for cid, val in cr.fetchall():
        items = [t.strip() for t in re.split(r'[,;\n]', val or '') if t.strip()]
        cr.execute('UPDATE sapiones_ats_config SET prohibited_topics = %s WHERE id = %s', (', '.join(items), cid))
