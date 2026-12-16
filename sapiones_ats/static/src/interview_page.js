/* Màn phỏng vấn Sapiones — tự lưu liên tục, chịu mất mạng (BRD FR5.5 + NFR "mạng yếu").
 *
 * Mỗi thay đổi → chờ 800ms → gửi /luu. Trước khi gửi, ghi bản nháp vào localStorage;
 * gửi xong mới xoá. Mất mạng / server lỗi → giữ bản nháp, tự gửi lại mỗi 10 giây và khi có mạng lại.
 * Mở lại trang mà còn bản nháp chưa gửi → khôi phục vào ô nhập rồi gửi.
 */
(function () {
    'use strict';
    const body = document.body;
    const IID = body.dataset.iid;
    const READONLY = body.dataset.readonly === '1';
    const KEY = 'sapiones_iv_draft_' + IID;
    const $ = (s, el) => (el || document).querySelector(s);
    const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
    const st = $('#save-st');
    let timer = null, saving = false, again = false, newSeq = 0;

    async function rpc(url, params) {
        const r = await fetch(url, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
            body: JSON.stringify({ jsonrpc: '2.0', method: 'call', params: params || {} }),
        });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const d = await r.json();
        if (d.error) throw new Error((d.error.data && d.error.data.message) || d.error.message || 'Lỗi');
        return d.result;
    }

    // ---------------------------------------------------------------- điểm tổng (tính ngay trên máy)
    function overall() {
        let sw = 0, s = 0;
        $$('.crit[data-score-id]').forEach(c => {
            const on = $('.r.on', c);
            if (on) { const w = parseFloat(c.dataset.weight) || 0; sw += w; s += w * parseInt(on.dataset.r, 10); }
        });
        const v = sw ? s / sw : 0;
        $('#ov').textContent = v.toFixed(2);
        $('#ovp').textContent = Math.round(v / 5 * 100);
    }

    // ---------------------------------------------------------------- thu dữ liệu
    function collect() {
        const scores = $$('.crit[data-score-id]').map(c => ({
            id: c.dataset.scoreId, rating: ($('.r.on', c) || {}).dataset ? $('.r.on', c).dataset.r : '',
            note: $('.s-note', c).value,
        }));
        const questions = [], new_questions = [];
        $$('.q').forEach(q => {
            const item = { name: $('.q-text', q).value, skipped: $('.q-skip', q).checked, answer_note: $('.q-note', q).value };
            if (q.dataset.qId) questions.push(Object.assign({ id: q.dataset.qId }, item));
            else new_questions.push(Object.assign({ key: q.dataset.newKey, criterion_id: q.closest('.crit').dataset.critId }, item));
        });
        return { scores, questions, new_questions, notes: $('#notes').value };
    }

    function setStatus(text, isErr) { st.textContent = text; st.classList.toggle('err', !!isErr); }

    async function save() {
        if (READONLY) return;
        if (saving) { again = true; return; }
        saving = true;
        const payload = collect();
        try { localStorage.setItem(KEY, JSON.stringify({ t: Date.now(), payload })); } catch (e) { /* hết chỗ / chế độ riêng tư */ }
        setStatus('Đang lưu…');
        try {
            const res = await rpc('/phong-van/' + IID + '/luu', payload);
            if (res.error) { setStatus(res.error, true); return; }
            Object.entries(res.new_ids || {}).forEach(([key, id]) => {
                const el = $('.q[data-new-key="' + key + '"]');
                if (el) { el.dataset.qId = id; delete el.dataset.newKey; }
            });
            try { localStorage.removeItem(KEY); } catch (e) { /* */ }
            setStatus('Đã lưu lúc ' + res.saved_at);
        } catch (e) {
            setStatus('Mất kết nối — đã lưu tạm trên máy, sẽ tự gửi lại', true);
        } finally {
            saving = false;
            if (again) { again = false; schedule(); }
        }
    }

    function schedule() { clearTimeout(timer); timer = setTimeout(save, 800); }

    // ---------------------------------------------------------------- khôi phục bản nháp chưa gửi
    function restoreDraft() {
        let d;
        try { d = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { d = null; }
        if (!d || !d.payload || READONLY) return false;
        const p = d.payload;
        (p.scores || []).forEach(s => {
            const c = $('.crit[data-score-id="' + s.id + '"]'); if (!c) return;
            $$('.r', c).forEach(b => b.classList.toggle('on', b.dataset.r === String(s.rating)));
            const on = $('.r.on', c); $('.rate-desc', c).textContent = on ? on.dataset.desc : '';
            $('.s-note', c).value = s.note || '';
        });
        (p.questions || []).forEach(q => {
            const el = $('.q[data-q-id="' + q.id + '"]'); if (!el) return;
            $('.q-text', el).value = q.name; $('.q-skip', el).checked = !!q.skipped; $('.q-note', el).value = q.answer_note || '';
            el.classList.toggle('skipped', !!q.skipped);
        });
        (p.new_questions || []).forEach(q => {
            const c = $('.crit[data-crit-id="' + q.criterion_id + '"]'); if (!c) return;
            const el = addQuestion(c); $('.q-text', el).value = q.name; $('.q-note', el).value = q.answer_note || '';
        });
        $('#notes').value = p.notes || '';
        setStatus('Đã khôi phục bản nháp chưa gửi');
        return true;
    }

    // ---------------------------------------------------------------- thao tác
    function addQuestion(crit) {
        const el = document.createElement('div');
        el.className = 'q'; el.dataset.newKey = 'n' + (++newSeq) + '_' + Date.now();
        el.innerHTML = '<div class="q-top"><span class="src">Tự thêm</span>' +
            '<label class="skip"><input type="checkbox" class="q-skip"/> Bỏ qua</label></div>' +
            '<textarea class="q-text" rows="2" placeholder="Nhập câu hỏi…"></textarea>' +
            '<textarea class="q-note" rows="2" placeholder="Ghi chú câu trả lời…"></textarea>';
        $('.qs', crit).appendChild(el);
        return el;
    }

    document.addEventListener('input', e => { if (e.target.matches('textarea')) schedule(); });
    document.addEventListener('change', e => {
        if (e.target.matches('.q-skip')) { e.target.closest('.q').classList.toggle('skipped', e.target.checked); schedule(); }
    });
    document.addEventListener('click', e => {
        const r = e.target.closest('.rate .r');
        if (r && !READONLY) {
            const c = r.closest('.crit');
            $$('.r', c).forEach(b => b.classList.toggle('on', b === r));
            $('.rate-desc', c).textContent = r.dataset.desc || '';
            overall(); schedule();
            return;
        }
        const add = e.target.closest('.add-q');
        if (add) { const el = addQuestion(add.closest('.crit')); $('.q-text', el).focus(); }
    });

    // ---------------------------------------------------------------- AI nhận xét
    function esc(s) { return String(s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]); }
    function renderAi(ai) {
        const box = $('#ai-body');
        if (!ai || ai.state === 'none') { box.innerHTML = '<p class="hint">Chấm điểm và ghi chú xong, bấm "Chạy AI nhận xét" để xem gợi ý trước khi kết luận.</p>'; return; }
        if (ai.state === 'error') { box.innerHTML = '<p class="err">AI chưa nhận xét được: ' + esc(ai.error) + '. Bạn vẫn kết luận bình thường.</p>'; return; }
        box.innerHTML =
            '<span class="ai-rec ' + esc(ai.recommendation) + '">AI đề xuất: ' + esc(ai.recommendation_label) + '</span>' +
            (ai.summary ? '<p>' + esc(ai.summary) + '</p>' : '') +
            (ai.strengths ? '<h3>Điểm mạnh</h3><pre>' + esc(ai.strengths) + '</pre>' : '') +
            (ai.weaknesses ? '<h3>Điểm cần lưu ý</h3><pre>' + esc(ai.weaknesses) + '</pre>' : '') +
            (ai.flags ? '<h3>Điểm thiếu nhất quán</h3><pre class="flags">' + esc(ai.flags) + '</pre>' : '');
    }
    const aiBtn = $('#btn-ai');
    if (aiBtn) aiBtn.addEventListener('click', async () => {
        aiBtn.disabled = true; aiBtn.textContent = 'AI đang đọc…';
        try { await save(); renderAi(await rpc('/phong-van/' + IID + '/ai-nhan-xet')); }
        catch (e) { renderAi({ state: 'error', error: e.message }); }
        finally { aiBtn.disabled = false; aiBtn.textContent = 'Chạy lại AI nhận xét'; }
    });

    const regen = $('#btn-regen');
    if (regen) regen.addEventListener('click', async () => {
        if (!confirm('Soạn lại câu hỏi? Câu hỏi AI/mặc định hiện có sẽ được thay; câu bạn tự thêm được giữ.')) return;
        regen.disabled = true; regen.textContent = 'Đang soạn…';
        try { await save(); const r = await rpc('/phong-van/' + IID + '/sinh-lai-cau-hoi'); if (r.error) alert(r.error); location.reload(); }
        catch (e) { alert('Không soạn lại được: ' + e.message); regen.disabled = false; regen.textContent = '↻ Sinh lại câu hỏi'; }
    });

    const noShow = $('#btn-noshow');
    if (noShow) noShow.addEventListener('click', async () => {
        if (!confirm('Đánh dấu ứng viên vắng buổi phỏng vấn này?')) return;
        const r = await rpc('/phong-van/' + IID + '/vang');
        if (r.error) alert(r.error); else location.reload();
    });

    // ---------------------------------------------------------------- kết luận
    const modal = $('#decide-modal');
    const btnDecide = $('#btn-decide');
    if (btnDecide) btnDecide.addEventListener('click', async () => { await save(); modal.hidden = false; });
    $('#decide-cancel').addEventListener('click', () => { modal.hidden = true; });
    $$('input[name="decision"]').forEach(i => i.addEventListener('change', () => {
        $('#reason-wrap').hidden = i.value !== 'fail' || !i.checked;
    }));
    $('#decide-ok').addEventListener('click', async () => {
        const d = ($('input[name="decision"]:checked') || {}).value;
        const err = $('#decide-err'); err.textContent = '';
        if (!d) { err.textContent = 'Chọn Đậu hoặc Trượt.'; return; }
        if (d === 'fail' && !$('#reason').value) { err.textContent = 'Kết luận Trượt phải có lý do.'; return; }
        try {
            const r = await rpc('/phong-van/' + IID + '/ket-luan', { decision: d, reason_id: $('#reason').value || null, note: $('#decision-note').value });
            if (r.error) { err.textContent = r.error; return; }
            try { localStorage.removeItem(KEY); } catch (e) { /* */ }
            location.reload();
        } catch (e) { err.textContent = 'Không gửi được (' + e.message + '). Kiểm tra mạng rồi thử lại.'; }
    });

    // ---------------------------------------------------------------- khởi động
    let ai = null; try { ai = JSON.parse($('#ai-body').dataset.ai || 'null'); } catch (e) { /* */ }
    renderAi(ai);
    if (restoreDraft()) schedule();
    overall();
    setInterval(() => { try { if (localStorage.getItem(KEY)) save(); } catch (e) { /* */ } }, 10000);
    window.addEventListener('online', () => save());
    window.addEventListener('beforeunload', e => {
        let pending = false; try { pending = !!localStorage.getItem(KEY); } catch (x) { /* */ }
        if (pending || timer && saving) { e.preventDefault(); e.returnValue = ''; }
    });
})();
