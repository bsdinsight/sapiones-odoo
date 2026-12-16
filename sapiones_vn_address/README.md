# Sapiones - Địa giới hành chính Việt Nam 2025 (`sapiones_vn_address`)

Bố cục địa chỉ Việt Nam theo cải cách hành chính **2025** (34 tỉnh/thành, bỏ cấp huyện/quận): **Quốc gia → Tỉnh/Thành phố → Phường/Xã → Số nhà, đường**. Module nền mã nguồn mở (**LGPL-3**) của Sapiones by [BSD](https://bsdinsight.com).

## Tính năng

- **Tỉnh/Thành phố**: `res.country.state` có sẵn trong Odoo 19 (34 tỉnh, mã `VN-XX`).
- **Phường/Xã**: danh mục dùng chung `frm.vn.ward` (3321 đơn vị) của module [`bsd_vn_address`](https://github.com/bsdinsight/bsd-vn-address). Danh mục và menu quản lý nằm ở module đó.
- `res.partner` mặc định quốc gia Việt Nam; ô Phường/Xã lọc theo Tỉnh đã chọn.

## Phụ thuộc

`base`, `bsd_vn_address`.

## Lịch sử

- 19.0.1.2.0: bỏ model cũ `sapiones.vn.ward`, menu và bộ nạp phường/xã riêng — dùng hẳn danh mục `frm.vn.ward` của `bsd_vn_address` (dữ liệu đã chuyển ở 19.0.1.1.0).
