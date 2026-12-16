# -*- coding: utf-8 -*-
"""Trước 19.0.1.7.0: ô "Địa chỉ" của cửa hàng chuyển thành chuỗi ghép tự động (Số nhà → Phường/Xã → Tỉnh).
Chép địa chỉ cũ sang ô mới "Số nhà, đường" TRƯỚC khi Odoo tính lại, để không mất dữ liệu."""


def migrate(cr, version):
    cr.execute("ALTER TABLE sapiones_store ADD COLUMN IF NOT EXISTS street varchar")
    cr.execute("UPDATE sapiones_store SET street = address WHERE street IS NULL AND coalesce(address, '') != ''")
