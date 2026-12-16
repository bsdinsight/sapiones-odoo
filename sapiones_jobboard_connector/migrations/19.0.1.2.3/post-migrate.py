def migrate(cr, version):
    """Địa chỉ mặc định cũ api.tuyendung.sapiones.com không tồn tại; sàn thật ở api.sapiones.com."""
    cr.execute("""UPDATE sapiones_jobboard_connector SET url = 'https://api.sapiones.com'
                  WHERE rtrim(url, '/') IN ('https://api.tuyendung.sapiones.com', 'http://api.tuyendung.sapiones.com')""")
