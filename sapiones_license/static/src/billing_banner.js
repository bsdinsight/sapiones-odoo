/** Dải nhắc thanh toán cho quản trị viên workspace SaaS (bản kê chưa thanh toán / khoá mềm). */
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";

const billingBannerService = {
    dependencies: ["notification"],
    start(env, { notification }) {
        rpc("/web/dataset/call_kw/sapiones.license/get_banner", {
            model: "sapiones.license", method: "get_banner", args: [], kwargs: {},
        }).then((b) => {
            if (!b) return;
            const buttons = b.url ? [{ name: "Xem bản kê", primary: true,
                onClick: () => window.open(b.url, "_blank") }] : [];
            notification.add(b.text, { type: b.type, sticky: true, title: "Gói dịch vụ Sapiones", buttons });
        }).catch(() => {});
    },
};
registry.category("services").add("sapiones_billing_banner", billingBannerService);
