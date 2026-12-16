# -*- coding: utf-8 -*-
"""Công tắc "Tuyển theo nhiều cửa hàng/chi nhánh" và danh sách "Tin đăng"."""
from odoo import api, fields, models
from odoo.fields import Domain


class AtsConfigMultiStore(models.Model):
    _inherit = 'sapiones.ats.config'

    multi_store = fields.Boolean(
        string='Tuyển theo nhiều cửa hàng/chi nhánh', compute='_compute_multi_store', inverse='_inverse_multi_store',
        help='Bật khi công ty tuyển cho nhiều cửa hàng/chi nhánh: hiện Vùng, Cửa hàng, chỉ tiêu theo cửa hàng và '
             'cho ứng viên chọn cửa hàng trên form ứng tuyển. Tắt chỉ ẩn đi, dữ liệu vẫn giữ nguyên. '
             'Áp dụng cho mọi công ty trong cơ sở dữ liệu.')

    @api.model
    def _multi_store_on(self):
        group = self.env.ref('sapiones_ats.group_multi_store', raise_if_not_found=False)
        return bool(group) and group in self.env.ref('base.group_user').sudo().all_implied_ids

    def _compute_multi_store(self):
        on = self._multi_store_on()
        for c in self:
            c.multi_store = on

    def _inverse_multi_store(self):
        want = any(self.mapped('multi_store'))
        if want != self._multi_store_on():
            self._set_multi_store(want)

    @api.model
    def _set_multi_store(self, on):
        user_group = self.env.ref('base.group_user').sudo()
        group = self.env.ref('sapiones_ats.group_multi_store').sudo()
        if on:
            user_group._apply_group(group)
        else:
            user_group._remove_group(group)


class RequisitionPublic(models.Model):
    _inherit = 'sapiones.recruitment.requisition'

    is_posted = fields.Boolean(string='Đang đăng công khai', compute='_compute_is_posted', search='_search_is_posted')

    @api.model
    def _posted_domain(self):
        """Tin đang công khai = yêu cầu đã duyệt VÀ đã đăng ít nhất một kênh (fanpage, feed việc làm…).
        Module sapiones_jobboard_connector mở rộng thêm tin đã đẩy lên tuyendung.sapiones.com."""
        channels = [[('posting_ids.state', '=', 'posted')]]
        feed_companies = self.env['sapiones.ats.config'].sudo().search([('feed_enabled', '=', True)]).company_id
        if feed_companies:
            channels.append([('in_feed', '=', True), ('company_id', 'in', feed_companies.ids)])
        return Domain.AND([[('state', '=', 'approved')], Domain.OR(channels)])

    def _compute_is_posted(self):
        posted = self.search(Domain.AND([[('id', 'in', self.ids)], self._posted_domain()])) if self.ids else self.browse()
        for r in self:
            r.is_posted = r in posted

    def _search_is_posted(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            return NotImplemented
        positive = (operator == '=') == value
        ids = self.search(self._posted_domain()).ids
        return [('id', 'in' if positive else 'not in', ids)]

    def _apply_stores(self):
        if not self.env['sapiones.ats.config']._multi_store_on():
            return self.env['sapiones.store']
        return super()._apply_stores()
