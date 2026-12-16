from unittest.mock import patch, MagicMock

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


def _resp(code, data):
    r = MagicMock(status_code=code, text=str(data))
    r.json.return_value = data
    return r


@tagged('post_install', '-at_install')
class TestJobboardConnect(TransactionCase):

    def setUp(self):
        super().setUp()
        self.icp = self.env['ir.config_parameter'].sudo()
        self.icp.set_param('sapiones_license.mode', 'onprem')
        self.icp.set_param('sapiones_ats.allow_jobboard', False)
        self.icp.set_param('sapiones_license.connect_token', False)
        self.conn = self.env['sapiones.jobboard.connector']._get()
        self.conn.write({'org_token': False, 'company_slug': False})
        self.lic = self.env['sapiones.license'].sudo()._get()
        self.lic.license_key = False
        self.req = self.env['sapiones.recruitment.requisition'].create({'job_title': 'Thu ngân'})
        self.req.action_submit(); self.req.action_approve()

    def test_default_url(self):
        self.assertEqual(self.env['sapiones.jobboard.connector'].new({}).url, 'https://api.sapiones.com')

    def test_no_license_no_connect_no_outbound(self):
        with patch('odoo.addons.sapiones_jobboard_connector.models.jobboard_connector.requests') as rq:
            with self.assertRaises(UserError) as e:
                self.conn._ensure_token()
            rq.post.assert_not_called()
        self.assertNotIn('bản quyền', str(e.exception))

    def test_register_by_connect_then_push(self):
        self.icp.set_param('sapiones_license.connect_token', 'ct-1')
        calls = []

        def fake(method, path, payload=None, token=None, timeout=30):
            calls.append(path)
            if path == '/api/connector/register-by-connect':
                self.assertEqual(payload['connect_token'], 'ct-1')
                return _resp(200, {'org_token': 'ot', 'company_slug': 'cong-ty'})
            return _resp(200, {'slug': 'thu-ngan', 'id': 1})
        with patch.object(type(self.conn), '_api', side_effect=fake):
            self.conn.action_register()
            self.assertEqual(self.icp.get_param('sapiones_ats.allow_jobboard'), '1')
            self.req.action_jb_publish()
        self.assertEqual(calls, ['/api/connector/register-by-connect', '/api/jobs'])
        self.assertTrue(self.req.jb_published)

    def test_post_limit_message(self):
        self.conn.org_token = 'ot'
        msg = 'Hôm nay công ty đã đăng đủ 20 tin mới. Tin này đăng được từ 0h ngày mai.'
        with patch.object(type(self.conn), '_api', return_value=_resp(429, {'error': msg, 'code': 'post_limit'})):
            with self.assertRaises(UserError) as e:
                self.req.action_jb_publish()
        self.assertEqual(str(e.exception), msg)
        self.assertFalse(self.req.jb_published)

    def test_after_connect_hook_and_disconnect(self):
        self.icp.set_param('sapiones_license.connect_token', 'ct-2')
        with patch.object(type(self.conn), '_api', return_value=_resp(200, {'org_token': 'ot2', 'company_slug': 'x'})):
            self.env['sapiones.license'].sudo()._get()._after_connect()
        self.assertEqual(self.conn.org_token, 'ot2')
        self.conn.action_disconnect()
        self.assertFalse(self.conn.connected)

    def test_after_connect_swallow_error(self):
        self.icp.set_param('sapiones_license.connect_token', 'ct-3')
        with patch.object(type(self.conn), '_api', return_value=_resp(503, {'error': 'x', 'code': 'provision_unavailable'})):
            self.env['sapiones.license'].sudo()._get()._after_connect()   # không ném lỗi
        self.assertFalse(self.conn.org_token)
