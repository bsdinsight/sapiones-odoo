/* Phỏng vấn sơ bộ với AI — khung chat cho ứng viên (không phụ thuộc framework). */
(function () {
    "use strict";
    var chat = document.getElementById("ps-chat");
    if (!chat) { return; }
    var token = chat.dataset.token;
    var form = document.getElementById("ps-form");
    var input = document.getElementById("ps-input");
    var send = document.getElementById("ps-send");
    var end = document.getElementById("ps-end");
    var progress = document.getElementById("ps-progress");
    var busy = false;
    var voiceUsed = false;   // câu đang gõ có dùng micro không → gửi input_mode

    function rpc(path, params) {
        return fetch("/phong-van-ai/" + encodeURIComponent(token) + path, {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({jsonrpc: "2.0", method: "call", params: params || {}}),
        }).then(function (r) { return r.json(); }).then(function (r) {
            if (r.error) { throw new Error((r.error.data && r.error.data.message) || "Lỗi kết nối"); }
            return r.result;
        });
    }
    function bottom() { window.scrollTo(0, document.body.scrollHeight); }
    function render(msgs) {
        chat.textContent = "";
        msgs.forEach(function (m) {
            var d = document.createElement("div");
            d.className = "ps-msg ps-" + m.role;
            d.textContent = m.content;
            chat.appendChild(d);
        });
        var answered = msgs.filter(function (m) { return m.role === "candidate"; }).length;
        progress.textContent = answered ? "Đã trả lời " + answered + " câu" : "";
        bottom();
    }
    function typing(on) {
        var t = document.getElementById("ps-typing");
        if (on && !t) {
            t = document.createElement("div");
            t.id = "ps-typing"; t.className = "ps-typing";
            t.innerHTML = "<i></i><i></i><i></i>";
            chat.appendChild(t); bottom();
        } else if (!on && t) { t.remove(); }
    }
    function finish(state) {
        if (state === "done") {
            if (form) { form.remove(); }
            end.style.display = "";
            bottom();
        }
    }
    function error(msg) {
        var e = document.createElement("div");
        e.className = "ps-err"; e.textContent = msg;
        chat.appendChild(e); bottom();
    }

    // ---- giọng nói: nhận dạng của trình duyệt (vi-VN); âm thanh không gửi lên máy chủ Sapiones ----
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    var mic = document.getElementById("ps-mic");
    var hint = document.getElementById("ps-mic-hint");
    var rec = null, listening = false, baseText = "";
    function stopMic() { if (rec && listening) { rec.stop(); } }
    if (SR && mic && input) {
        mic.hidden = false;
        if (hint) {
            hint.textContent = "Có thể bấm 🎤 để nói, sửa lại chữ rồi bấm Gửi. Lưu ý: khi dùng micro, trình duyệt "
                + "có thể gửi giọng nói tới nhà cung cấp trình duyệt (như Google, Apple) để chuyển thành chữ. "
                + "Không muốn vậy thì cứ gõ chữ.";
        }
        mic.addEventListener("click", function () {
            if (listening) { stopMic(); return; }
            rec = new SR();
            rec.lang = "vi-VN"; rec.interimResults = true; rec.continuous = true;
            baseText = input.value ? input.value.replace(/\s*$/, " ") : "";
            rec.onresult = function (ev) {
                var t = "";
                for (var i = 0; i < ev.results.length; i++) { t += ev.results[i][0].transcript; }
                input.value = (baseText + t).slice(0, 1500);
                input.dispatchEvent(new Event("input"));
                voiceUsed = true;
            };
            rec.onerror = function (ev) {
                if (hint && (ev.error === "not-allowed" || ev.error === "service-not-allowed")) {
                    hint.textContent = "Trình duyệt chưa cho dùng micro. Bạn vẫn gõ chữ được.";
                    mic.hidden = true;
                }
            };
            rec.onend = function () { listening = false; mic.classList.remove("on"); };
            try { rec.start(); listening = true; mic.classList.add("on"); } catch (e) { listening = false; }
        });
    }
    // ---- đọc câu hỏi thành tiếng (giọng tiếng Việt của máy, nếu có) ----
    var speakBtn = document.getElementById("ps-speak");
    var speakOn = false;
    function viVoice() {
        if (!window.speechSynthesis) { return null; }
        return window.speechSynthesis.getVoices().filter(function (v) { return /^vi/i.test(v.lang); })[0] || null;
    }
    function speakLast(msgs) {
        if (!speakOn || !viVoice()) { return; }
        var ai = msgs.filter(function (m) { return m.role === "ai"; });
        if (!ai.length) { return; }
        var u = new SpeechSynthesisUtterance(ai[ai.length - 1].content);
        u.voice = viVoice(); u.lang = "vi-VN";
        window.speechSynthesis.cancel(); window.speechSynthesis.speak(u);
    }
    function initSpeak() {
        if (speakBtn && viVoice()) {
            speakBtn.hidden = false;
            speakBtn.onclick = function () {
                speakOn = !speakOn;
                speakBtn.textContent = "🔈 Đọc câu hỏi thành tiếng: " + (speakOn ? "bật" : "tắt");
                if (!speakOn) { window.speechSynthesis.cancel(); }
                else {
                    var all = Array.prototype.map.call(chat.querySelectorAll(".ps-ai"), function (d) {
                        return {role: "ai", content: d.textContent}; });
                    speakLast(all);
                }
            };
        }
    }
    if (window.speechSynthesis) {
        initSpeak();
        window.speechSynthesis.onvoiceschanged = initSpeak;
    }

    bottom();
    finish(chat.dataset.state);
    if (!form) { return; }
    input.addEventListener("input", function () {
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 160) + "px";
    });
    input.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" && !ev.shiftKey && window.matchMedia("(pointer:fine)").matches) {
            ev.preventDefault(); form.requestSubmit();
        }
    });
    form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var text = input.value.trim();
        if (!text || busy) { return; }
        busy = true; send.disabled = true;
        var mine = document.createElement("div");
        mine.className = "ps-msg ps-candidate"; mine.textContent = text;
        chat.appendChild(mine);
        input.value = ""; input.style.height = "";
        typing(true);
        var mode = voiceUsed ? "voice" : "text";
        voiceUsed = false; stopMic();
        rpc("/tra-loi", {text: text, input_mode: mode}).then(function (res) {
            typing(false);
            if (res.messages) { render(res.messages); speakLast(res.messages); }
            if (res.error) { error(res.error); if (!res.messages) { input.value = text; } }
            finish(res.state);
        }).catch(function (e) {
            typing(false); input.value = text;
            error("Chưa gửi được (" + e.message + "). Kiểm tra kết nối rồi bấm Gửi lại.");
            mine.remove();
        }).finally(function () { busy = false; send.disabled = false; input.focus(); });
    });
})();
