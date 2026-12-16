# -*- coding: utf-8 -*-
"""Địa chỉ Việt Nam 2 cấp (cải cách 2025: Tỉnh/Thành phố → Phường/Xã) cho phân hệ Tuyển dụng.

Dùng địa giới chung của BSD (module ``bsd_vn_address``: Tỉnh = ``res.country.state``, Phường/Xã = ``frm.vn.ward``),
cùng cách làm form như Agrione: Quốc gia (mặc định VN) → Tỉnh/TP → Phường/Xã (lọc theo tỉnh) → Số nhà, đường.

* Cửa hàng: địa chỉ đủ 4 ô; ô "Địa chỉ" cũ thành chuỗi ghép tự động (form ứng tuyển, email, báo cáo vẫn dùng).
* Ứng viên: nơi ở hiện tại (Tỉnh + Phường/Xã) hỏi ngay trên form ứng tuyển — để gợi ý cửa hàng gần nhà.
* Trường nhận việc kiểu "Địa chỉ VN": ứng viên chọn Tỉnh → Phường/Xã rồi gõ số nhà (vd. địa chỉ thường trú).
"""
import re

from odoo import api, fields, models


def ward_label(ward):
    """'Bình Thạnh (phường)' → 'Phường Bình Thạnh' (cách viết địa chỉ thông thường)."""
    if not ward:
        return ''
    m = re.match(r'^(.*?)\s*\((phường|xã|đặc khu|thị trấn)\)\s*$', ward.name or '', re.I)
    return '%s %s' % (m.group(2).capitalize(), m.group(1)) if m else ward.name


def vn_country(env):
    return env.ref('base.vn', raise_if_not_found=False)


def join_address(street, ward, state):
    return ', '.join(p for p in ((street or '').strip(), ward_label(ward), state.name if state else '') if p)


class Store(models.Model):
    _inherit = 'sapiones.store'

    country_id = fields.Many2one('res.country', string='Quốc gia', default=lambda self: vn_country(self.env))
    state_id = fields.Many2one('res.country.state', string='Tỉnh / Thành phố', tracking=True, index=True,
                               domain="[('country_id', '=', country_id)]")
    vn_ward_id = fields.Many2one('frm.vn.ward', string='Phường / Xã', tracking=True, index=True,
                                 domain="[('state_id', '=', state_id)]")
    street = fields.Char(string='Số nhà, đường', tracking=True)
    address = fields.Char(string='Địa chỉ', compute='_compute_address', store=True,
                          help='Ghép tự động từ Số nhà, đường → Phường/Xã → Tỉnh/TP.')

    @api.depends('street', 'vn_ward_id', 'state_id')
    def _compute_address(self):
        for s in self:
            s.address = join_address(s.street, s.vn_ward_id, s.state_id)

    @api.onchange('state_id')
    def _onchange_state_clear_ward(self):
        if self.vn_ward_id and self.vn_ward_id.state_id != self.state_id:
            self.vn_ward_id = False

    @api.onchange('vn_ward_id')
    def _onchange_ward_set_state(self):
        if self.vn_ward_id and self.vn_ward_id.state_id != self.state_id:
            self.state_id = self.vn_ward_id.state_id


class Candidate(models.Model):
    _inherit = 'sapiones.candidate'

    home_state_id = fields.Many2one('res.country.state', string='Nơi ở — Tỉnh / TP', index=True,
                                    domain="[('country_id.code', '=', 'VN')]")
    home_ward_id = fields.Many2one('frm.vn.ward', string='Nơi ở — Phường / Xã', index=True,
                                   domain="[('state_id', '=', home_state_id)]")
    home_address = fields.Char(string='Nơi ở hiện tại', compute='_compute_home_address')

    @api.depends('home_ward_id', 'home_state_id')
    def _compute_home_address(self):
        for c in self:
            c.home_address = join_address('', c.home_ward_id, c.home_state_id) or False

    @api.onchange('home_state_id')
    def _onchange_home_state(self):
        if self.home_ward_id and self.home_ward_id.state_id != self.home_state_id:
            self.home_ward_id = False


class AtsConfig(models.Model):
    _inherit = 'sapiones.ats.config'

    apply_ask_address = fields.Selection([('off', 'Không hỏi'), ('optional', 'Hỏi, không bắt buộc'),
                                          ('required', 'Bắt buộc')],
                                         string='Hỏi nơi ở trên form ứng tuyển', default='optional', required=True,
                                         help='Tỉnh/TP + Phường/Xã nơi ứng viên đang ở — dùng để gợi ý cửa hàng gần nhà.')


class OnboardField(models.Model):
    _inherit = 'sapiones.onboard.field'

    input_type = fields.Selection(selection_add=[('vn_address', 'Địa chỉ VN (Tỉnh → Phường/Xã → Số nhà)')],
                                  ondelete={'vn_address': 'set default'})
