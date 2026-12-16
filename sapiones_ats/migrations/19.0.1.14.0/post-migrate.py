"""AI chuyển sang gọi qua máy chủ Sapiones: bỏ 5 ô cấu hình nhà cung cấp AI. Xoá hẳn cột để khoá AI khách đã
nhập (ai_api_key) không còn nằm lại trong DB."""
import logging

_logger = logging.getLogger(__name__)

DROPPED = ('ai_provider', 'ai_base_url', 'ai_model', 'ai_api_key', 'ai_timeout')


def migrate(cr, version):
    for col in DROPPED:
        cr.execute('ALTER TABLE sapiones_ats_config DROP COLUMN IF EXISTS "%s"' % col)
    _logger.info('sapiones_ats: đã xoá cột cấu hình AI cũ %s', ', '.join(DROPPED))
