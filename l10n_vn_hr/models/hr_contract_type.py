from odoo import api, models

# Bản dịch tiếng Việt của module hr (Odoo gốc) dịch nhầm hai loại hợp đồng mặc định thành
# "Địa chỉ thường trú" / "Địa chỉ tạm trú". Tên đúng theo Bộ luật Lao động 2019 Điều 20 khoản 1.
VN_CONTRACT_TYPE_NAMES = {
    'hr.contract_type_permanent': ('Không xác định thời hạn', ('Địa chỉ thường trú', 'Permanent')),
    'hr.contract_type_temporary': ('Xác định thời hạn', ('Địa chỉ tạm trú', 'Temporary')),
}


class HrContractType(models.Model):
    _inherit = 'hr.contract.type'

    @api.model
    def _l10n_vn_fix_contract_type_names(self):
        if not self.env['res.lang']._lang_get('vi_VN'):
            return
        for xmlid, (name, wrong) in VN_CONTRACT_TYPE_NAMES.items():
            rec = self.env.ref(xmlid, raise_if_not_found=False)
            # Chỉ sửa khi tên vẫn là bản dịch sai hoặc còn tiếng Anh: không ghi đè tên khách tự đặt.
            if rec and (rec.with_context(lang='vi_VN').name or '').strip() in wrong:
                rec.update_field_translations('name', {'vi_VN': name})


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _load_module_terms(self, modules, langs, overwrite=False):
        # Nạp/nạp lại bản dịch hr (cài tiếng Việt, cập nhật ngôn ngữ) sẽ ghi lại bản dịch sai: sửa lại sau đó.
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        if 'vi_VN' in langs:
            self.env['hr.contract.type']._l10n_vn_fix_contract_type_names()
        return res
