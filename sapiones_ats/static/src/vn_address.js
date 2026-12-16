/* Ô chọn địa chỉ VN trên trang công khai: chọn Tỉnh/TP → nạp Phường/Xã của tỉnh đó.
 * <select data-vn-state="K">  và  <select data-vn-ward="K" data-selected="id">  cùng khoá K.
 * Trang ứng tuyển: chọn tỉnh nơi ở thì đưa các cửa hàng cùng tỉnh lên đầu danh sách (option có data-state). */
(function () {
    'use strict';
    const cache = {};
    function loadWards(stateId) {
        if (!stateId) return Promise.resolve([]);
        if (!cache[stateId]) {
            cache[stateId] = fetch('/sapiones/vn/phuong-xa?tinh=' + encodeURIComponent(stateId))
                .then((r) => (r.ok ? r.json() : [])).catch(() => []);
        }
        return cache[stateId];
    }
    function fill(wardSel, stateId) {
        const keep = wardSel.dataset.selected || '';
        wardSel.disabled = !stateId;
        wardSel.innerHTML = '<option value="">' + (stateId ? '— Đang tải… —' : '— Chọn Tỉnh / TP trước —') + '</option>';
        loadWards(stateId).then((rows) => {
            if (wardSel.dataset.stateNow !== String(stateId || '')) return;   // người dùng đã đổi tỉnh khác
            wardSel.innerHTML = '<option value="">— Chọn Phường / Xã —</option>' + rows.map((w) =>
                '<option value="' + w.id + '"' + (String(w.id) === keep ? ' selected' : '') + '>' +
                w.name.replace(/[<>&"]/g, '') + '</option>').join('');
        });
    }
    function sortStores(stateId) {
        document.querySelectorAll('select.sel[data-stores]').forEach((sel) => {
            const opts = [...sel.options].slice(1);
            opts.sort((a, b) => (b.dataset.state === String(stateId)) - (a.dataset.state === String(stateId)));
            opts.forEach((o) => sel.appendChild(o));
        });
    }
    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('select[data-vn-state]').forEach((stSel) => {
            const wardSel = document.querySelector('select[data-vn-ward="' + stSel.dataset.vnState + '"]');
            const run = (first) => {
                if (!first && wardSel) wardSel.dataset.selected = '';
                if (wardSel) { wardSel.dataset.stateNow = stSel.value; fill(wardSel, stSel.value); }
                if (stSel.dataset.sortStores && stSel.value) sortStores(stSel.value);
            };
            stSel.addEventListener('change', () => run(false));
            run(true);
        });
    });
})();
