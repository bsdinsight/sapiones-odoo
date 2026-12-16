"""Kết nối HRIS gọi API đang chạy trước bản này coi như công ty đã đồng ý gửi dữ liệu: bật outbound_consent
để không ngắt đồng bộ đang dùng. Kết nối tạo mới từ bản này mặc định chưa đồng ý."""


def migrate(cr, version):
    cr.execute("""UPDATE sapiones_hris_connector SET outbound_consent = TRUE
                  WHERE kind IN ('workday', 'successfactors', 'rest') AND active""")
