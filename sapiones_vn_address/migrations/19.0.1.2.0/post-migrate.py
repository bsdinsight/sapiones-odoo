"""Bỏ bảng phường/xã cũ sapiones_vn_ward: dữ liệu đã chuyển sang frm.vn.ward (bsd_vn_address) ở 19.0.1.1.0,
model đã gỡ khỏi mã ở bản này. Chỉ xoá khi không còn khoá ngoại nào trỏ vào bảng."""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("SELECT to_regclass('sapiones_vn_ward')")
    if not cr.fetchone()[0]:
        return
    cr.execute("""SELECT conrelid::regclass::text, conname FROM pg_constraint
                  WHERE contype = 'f' AND confrelid = 'sapiones_vn_ward'::regclass""")
    refs = cr.fetchall()
    if refs:
        _logger.warning('Giữ bảng sapiones_vn_ward vì còn khoá ngoại: %s', refs)
        return
    cr.execute('DROP TABLE sapiones_vn_ward')
    _logger.info('Đã xoá bảng cũ sapiones_vn_ward')
