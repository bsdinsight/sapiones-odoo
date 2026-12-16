import io
import json
import urllib.error
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.sapiones_license.models.ai_client import SapionesAIError

URLOPEN = 'odoo.addons.sapiones_license.models.ai_client.urllib.request.urlopen'
LIC = 'odoo.addons.sapiones_license.models.license._verify_token'


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok(data):
    return _Resp(json.dumps(data).encode())


def _http_err(code, data):
    return urllib.error.HTTPError('u', code, 'x', {}, io.BytesIO(json.dumps(data).encode()))


@tagged('post_install', '-at_install', 'sapiones_license')
class TestAIMayChu(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env['ir.config_parameter'].sudo()
        cls.L = cls.env['sapiones.license'].sudo()
        cls.ICP.set_param('sapiones_license.mode', '')
        cls.ICP.set_param('sapiones_license.connect_token', False)
        cls.ICP.set_param('sapiones_license.tenant_token', False)
        cls.L._get().license_key = False

    def test_chua_ket_noi(self):
        self.assertFalse(self.L._ai_connected())
        with patch(URLOPEN) as up, self.assertRaises(SapionesAIError) as e:
            self.L._ai_quota()
        self.assertEqual(e.exception.code, 'not_connected')
        up.assert_not_called()

    def test_header_theo_kenh(self):
        self.ICP.set_param('sapiones_license.mode', 'saas')
        self.ICP.set_param('sapiones_license.tenant_token', 'tt')
        self.assertEqual(self.L._ai_headers()['Authorization'], 'Bearer tt')
        self.assertEqual(self.L._ai_headers()['X-Sapiones-Workspace'], self.env.cr.dbname)
        self.ICP.set_param('sapiones_license.mode', '')
        self.ICP.set_param('sapiones_license.connect_token', 'spc_x')
        self.assertEqual(self.L._ai_headers()['Authorization'], 'Bearer spc_x')
        self.ICP.set_param('sapiones_license.connect_token', False)
        with patch(LIC, return_value={'cust': 'K', 'seats': 10, 'apps': '*'}):
            lic = self.L._get()
            lic.license_key = 'SAP1.a.b'
            lic.invalidate_recordset()
            lic._compute_license()
            self.assertEqual(self.L._ai_headers()['Authorization'], 'License SAP1.a.b')

    def test_candidate_ref(self):
        r1, r2 = self.L._ai_candidate_ref(5), self.L._ai_candidate_ref(5)
        self.assertEqual(r1, r2)
        self.assertEqual(len(r1), 64)
        self.assertNotEqual(r1, self.L._ai_candidate_ref(6))

    def test_ket_noi_va_quota(self):
        with patch(URLOPEN, side_effect=[_ok({'ok': True, 'request_id': 'r', 'expires_in': 600})]) as up:
            self.assertEqual(self.L._connect_start('hr@a.vn', 'Cty A')['request_id'], 'r')
            self.assertNotIn('Authorization', up.call_args[0][0].headers)
        q = {'ok': True, 'free_total': 10, 'free_left': 7, 'credit_balance': 500000, 'price': 53000, 'buy_url': 'https://b'}
        with patch(URLOPEN, side_effect=[_ok({'ok': True, 'connect_token': 'spc_t', 'company_key': 'email:hr@a.vn',
                                              'company': 'Cty A'}), _ok(q)]):
            self.L._connect_verify('r', '123456')
        self.assertEqual(self.ICP.get_param('sapiones_license.connect_token'), 'spc_t')
        self.assertTrue(self.L._ai_connected())
        lic = self.L._get()
        self.assertEqual((lic.ai_free_left, lic.ai_credit_balance, lic.ai_buy_url), (7, 500000, 'https://b'))
        self.assertIn('7/10', lic.ai_status)
        self.L._connect_disconnect()
        self.assertFalse(self.L._ai_connected())

    def test_loi_het_credit_va_trung_mst(self):
        self.ICP.set_param('sapiones_license.connect_token', 'spc_t')
        err = {'ok': False, 'error': 'need_credit', 'message': 'Hết', 'buy_url': 'https://mua', 'credit_balance': 0,
               'price': 53000}
        with patch(URLOPEN, side_effect=_http_err(402, err)), self.assertRaises(SapionesAIError) as e:
            self.L._ai_start_interview('a' * 64)
        self.assertEqual((e.exception.code, e.exception.buy_url), ('need_credit', 'https://mua'))
        with patch(URLOPEN, side_effect=_http_err(409, {'error': 'company_exists', 'message': 'x',
                                                         'owner_hint': 'h***@a.vn'})), \
                self.assertRaises(SapionesAIError) as e:
            self.L._connect_verify('r', '1')
        self.assertEqual((e.exception.code, e.exception.owner_hint), ('company_exists', 'h***@a.vn'))
        with patch(URLOPEN, side_effect=urllib.error.URLError('mất mạng')), self.assertRaises(SapionesAIError) as e:
            self.L._ai_complete('a' * 64, 'screen_cv', 's', [{'role': 'user', 'content': 'x'}])
        self.assertEqual(e.exception.code, 'ai_unavailable')

    def test_complete_gui_dung_dang(self):
        self.ICP.set_param('sapiones_license.connect_token', 'spc_t')
        with patch(URLOPEN, return_value=_ok({'ok': True, 'text': 'Kết quả', 'usage': {'input_tokens': 5}})) as up:
            res = self.L._ai_complete('b' * 64, 'interview', 'hệ thống', [{'role': 'user', 'content': 'trả lời'}], 300)
        req = up.call_args[0][0]
        body = json.loads(req.data)
        self.assertTrue(req.full_url.endswith('/v1/ai/complete'))
        self.assertEqual((body['purpose'], body['max_tokens'], body['candidate_ref']), ('interview', 300, 'b' * 64))
        self.assertEqual(res['text'], 'Kết quả')

    def test_saas_dong_bo_kem_ai(self):
        self.L._billing_apply({'paid_admin': 0, 'ai_free_left': 4, 'ai_free_total': 10, 'ai_credit_balance': 106000,
                               'ai_price': 53000, 'ai_buy_url': 'https://m'})
        lic = self.L._get()
        self.assertEqual((lic.ai_free_left, lic.ai_credit_balance), (4, 106000))
