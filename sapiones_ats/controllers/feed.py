# -*- coding: utf-8 -*-
"""Feed việc làm dạng XML phổ biến (cấu trúc kiểu Indeed: <source><job>...) để các trang tổng hợp việc làm
tự đọc tin đang tuyển. Chỉ gồm tin ĐÃ DUYỆT và được đánh dấu "Có trong feed"; tin đóng tự biến mất."""
import html
import re
from email.utils import format_datetime
from datetime import timezone
from xml.etree import ElementTree as ET

from odoo import fields, http
from odoo.http import request


def _plain(value):
    text = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', value or '', flags=re.S | re.I)
    return html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', text))).strip()


class AtsFeedController(http.Controller):

    @http.route('/viec-lam/feed.xml', type='http', auth='public', methods=['GET'], sitemap=False)
    def feed(self, **kw):
        env = request.env
        cfg = env['sapiones.ats.config'].sudo()._get()
        if not cfg.feed_enabled:
            return request.not_found()
        company = env.company.sudo()
        base = env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        reqs = env['sapiones.recruitment.requisition'].sudo().search(
            [('state', '=', 'approved'), ('in_feed', '=', True)], order='write_date desc', limit=500)

        def rfc(dt):
            return format_datetime((dt or fields.Datetime.now()).replace(tzinfo=timezone.utc))

        root = ET.Element('source')
        ET.SubElement(root, 'publisher').text = company.name
        ET.SubElement(root, 'publisherurl').text = company.website or base
        ET.SubElement(root, 'lastBuildDate').text = rfc(fields.Datetime.now())
        for r in reqs:
            job = ET.SubElement(root, 'job')
            ET.SubElement(job, 'title').text = r.job_title
            ET.SubElement(job, 'date').text = rfc(r.create_date)
            ET.SubElement(job, 'referencenumber').text = '%s-%s' % (company.id, r.id)
            ET.SubElement(job, 'url').text = '%s?src=feed' % r.apply_url
            ET.SubElement(job, 'company').text = company.name
            stores = r.store_ids
            ET.SubElement(job, 'city').text = r.work_location or ', '.join(stores.mapped('name')) or (company.city or '')
            ET.SubElement(job, 'country').text = 'VN'
            ET.SubElement(job, 'description').text = _plain(r.job_description) or _plain(r.reason) or r.job_title
            if r.salary_min or r.salary_max:
                fmt = lambda v: '{:,.0f}'.format(v).replace(',', '.')
                ET.SubElement(job, 'salary').text = '%s%s VND' % (
                    fmt(r.salary_min) if r.salary_min else '', (' - ' + fmt(r.salary_max)) if r.salary_max else '')
            ET.SubElement(job, 'jobtype').text = 'parttime' if r.employment_type == 'part_time' else 'fulltime'
            if r.date_needed:
                ET.SubElement(job, 'expirationdate').text = r.date_needed.strftime('%Y-%m-%d')
        body = b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding='utf-8')
        return request.make_response(body, headers=[('Content-Type', 'application/xml; charset=utf-8'),
                                                    ('Cache-Control', 'public, max-age=900')])
