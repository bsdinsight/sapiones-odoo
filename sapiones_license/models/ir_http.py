import logging
import time

from odoo import SUPERUSER_ID, api, models
from odoo.http import request

_logger = logging.getLogger(__name__)

# (db, uid) -> lần ghi gần nhất trong tiến trình này, để không chạm DB ở mọi request.
_SEEN = {}
_THROTTLE_SECONDS = 3600


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _authenticate(cls, endpoint):
        super()._authenticate(endpoint)
        cls._sapiones_note_web_use()

    @classmethod
    def _sapiones_note_web_use(cls):
        """Ghi người dùng web / cổng /my mở Sapiones trong tháng (đếm "người dùng" tính phí,
        sapiones_license). Cursor riêng: request có thể chỉ đọc; lỗi thì bỏ qua."""
        try:
            # Phiên đã được _authenticate_explicit kiểm (sai thì đã đăng xuất). Lấy uid từ phiên vì
            # trang /odoo khai báo auth='none' nên request.env.uid rỗng dù đã đăng nhập.
            uid = request.session.uid
            if not uid or uid == SUPERUSER_ID:
                return
            key = (request.env.cr.dbname, uid)
            now = time.monotonic()
            if now - _SEEN.get(key, -_THROTTLE_SECONDS) < _THROTTLE_SECONDS:
                return
            _SEEN[key] = now
            with request.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                # Ghi cả bản cài riêng: ngưỡng miễn phí không mã cũng đếm người dùng web (15/12/2026).
                env['res.users'].browse(uid)._sapiones_touch_web()
        except Exception:  # noqa: BLE001 — không để việc đếm làm hỏng trang
            _logger.debug('Sapiones: không ghi được lần mở web', exc_info=True)
