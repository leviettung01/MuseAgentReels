// Live 2-Way Agent Bridge UI (Antigravity <-> Meta Muse AI <-> User)
let _abPollTimer = null;
let _abLastSig = "";

function _abRoleLabel(role) {
  const r = String(role || "").toLowerCase();
  if (r === "anti") return "ANTIGRAVITY";
  if (r === "muse") return "MUSE AI";
  if (r === "user") return "BẠN";
  if (r === "all") return "CẢ 2";
  return r.toUpperCase();
}

function _abSchedulePoll() {
  if (_abPollTimer) clearTimeout(_abPollTimer);
  _abPollTimer = setTimeout(() => {
    if (typeof STATE !== "undefined" && STATE.currentTab === "agent") {
      loadAgentBridge(true);
    } else {
      _abPollTimer = null;
    }
  }, 3000);
}

async function loadAgentBridge(silent = false) {
  const box = document.getElementById("ab-chat-box");
  if (!box) return;
  try {
    const res = await api("/api/v1/agent-bridge/messages?thread_id=all&limit=120");
    const msgs = res.messages || [];
    const sum = res.summary || { total: 0, unread_for_muse: 0, unread_for_anti: 0 };

    const bMuse = document.getElementById("ab-badge-muse");
    const bAnti = document.getElementById("ab-badge-anti");
    if (bMuse) {
      bMuse.textContent = `Muse chờ: ${sum.unread_for_muse || 0}`;
      bMuse.style.borderColor = (sum.unread_for_muse || 0) > 0 ? "rgba(167,139,250,0.7)" : "";
      bMuse.style.color = (sum.unread_for_muse || 0) > 0 ? "#ddd6fe" : "";
    }
    if (bAnti) {
      bAnti.textContent = `Anti chờ: ${sum.unread_for_anti || 0}`;
      bAnti.style.borderColor = (sum.unread_for_anti || 0) > 0 ? "rgba(56,189,248,0.7)" : "";
      bAnti.style.color = (sum.unread_for_anti || 0) > 0 ? "#7dd3fc" : "";
    }

    const last = msgs.length ? msgs[msgs.length - 1] : null;
    const sig = `${msgs.length}|${last ? last.id : ""}|${last ? last.status : ""}|${sum.unread_for_muse}|${sum.unread_for_anti}`;
    if (silent && sig === _abLastSig) {
      _abSchedulePoll();
      return;
    }
    const nearBottom = !_abLastSig || (box.scrollHeight - box.scrollTop - box.clientHeight < 70);
    _abLastSig = sig;

    if (!msgs.length) {
      box.innerHTML =
        `<div class="ab-empty">` +
        `Chưa có tin nhắn nào giữa <b>Antigravity</b> và <b>Meta Muse AI</b>.<br>` +
        `Bấm <b>📋 Copy Prompt Lắng Nghe Cho Muse</b> rồi dán vào khung chat Muse AI để kích hoạt chế độ hỏi – đáp 2 chiều trực tiếp.` +
        `</div>`;
      _abSchedulePoll();
      return;
    }

    const html = msgs.map((m) => {
      const s = String(m.sender || "anti").toLowerCase();
      const cls = s === "muse" ? "ab-muse" : (s === "user" ? "ab-user" : "ab-anti");
      const st = String(m.status || "unread").toLowerCase();
      const hasData = m.data && typeof m.data === "object" && Object.keys(m.data).length > 0;
      const tidChip = m.thread_id && m.thread_id !== "default" ? `<span class="ab-chip">#${esc(m.thread_id)}</span>` : "";
      const repHtml = m.reply_to ? `<div class="ab-reply-ref mono">↩ Trả lời ${esc(m.reply_to)}</div>` : "";
      const subjHtml = m.subject ? `<div class="ab-subj">${esc(m.subject)}</div>` : "";
      const dataHtml = hasData
        ? `<details class="ab-data"><summary>📎 Dữ liệu đính kèm (JSON)</summary><pre class="code-box">${esc(JSON.stringify(m.data, null, 2))}</pre></details>`
        : "";
      return (
        `<div class="ab-msg ${cls}">` +
          `<div class="ab-meta">` +
            `<span class="ab-sender">${esc(_abRoleLabel(s))}</span>` +
            `<span>→ ${esc(_abRoleLabel(m.recipient))}</span>` +
            tidChip +
            `<span class="ab-chip">${esc(m.kind || "note")}</span>` +
            `<span class="ab-chip ${esc(st)}">${esc(st)}</span>` +
            `<span class="mono" style="margin-left:auto">${esc(m.id)} · ${esc(m.time_str || "")}</span>` +
          `</div>` +
          repHtml +
          subjHtml +
          `<div class="ab-body">${esc(m.body || "")}</div>` +
          dataHtml +
        `</div>`
      );
    }).join("");

    box.innerHTML = html;
    if (nearBottom) {
      box.scrollTop = box.scrollHeight;
    }
  } catch (err) {
    if (!silent) {
      box.innerHTML = `<div class="ab-empty">Không tải được Agent Bridge: ${esc(err.message || err)}</div>`;
    }
  }
  _abSchedulePoll();
}

async function sendUserBridgeMsg() {
  const inp = document.getElementById("ab-input");
  const rec = document.getElementById("ab-recipient");
  const tid = document.getElementById("ab-thread");
  if (!inp) return;
  const body = (inp.value || "").trim();
  if (!body) return;
  try {
    await api("/api/v1/agent-bridge/send", {
      method: "POST",
      body: JSON.stringify({
        sender: "user",
        recipient: rec ? rec.value : "all",
        thread_id: (tid && tid.value.trim()) || "default",
        kind: "note",
        body,
      }),
    });
    inp.value = "";
    _abLastSig = "";
    await loadAgentBridge(false);
  } catch (err) {
    toast(`Lỗi gửi tin: ${err.message || err}`, "err");
  }
}

async function copyMuseListenerPrompt() {
  let mcpUrl = (document.getElementById("tunnel-mcp-url")?.value || "").trim();
  let mcpUrlTok = (document.getElementById("tunnel-mcp-url-token")?.value || "").trim();
  try {
    const st = await api("/api/v1/mcp/tunnel/status");
    if (st.mcp_url) mcpUrl = st.mcp_url;
    if (st.mcp_url_with_token) mcpUrlTok = st.mcp_url_with_token;
  } catch {
    // fallback to current input values
  }

  const connLine = mcpUrlTok
    ? `- URL MCP (gắn sẵn token, KHÔNG thay bằng placeholder hsurr:): ${mcpUrlTok}\n- Hoặc dùng URL: ${mcpUrl} với Authorization: Bearer <token thật>`
    : `- URL MCP: ${mcpUrl || "(hãy bật HTTPS Tunnel trước)"}`;

  const prompt =
`Kết nối / reload Custom Connector "Muse Agent Studio" (Streamable HTTP) với thông tin sau (tunnel chạy độc lập, giữ nguyên link khi server restart):
${connLine}

Sau khi reload thấy đủ 66 công cụ (bao gồm Agent Bridge, VIA/Proxy sạch, Link Engine, Analytics/FB Spy, Inbox/Group, selector_health), hãy kích hoạt chế độ phối hợp 2 chiều với Antigravity ("anti"):
1. Gọi ngay muse_bridge_inbox(wait_seconds=25) để kiểm tra câu hỏi/yêu cầu mới từ Antigravity hoặc từ anh.
2. Khi có tin nhắn:
   - Nếu là câu hỏi chẩn đoán giao diện/Facebook/Extension: chỉ thực hiện thao tác ĐỌC-ONLY (kiểm tra DOM, selector, số lượng Page, URL, hoặc dry_run). TUYỆT ĐỐI không gửi cookie, mật khẩu, token hay tự ý bấm đăng bài công khai nếu anh chưa duyệt.
   - Trả lời ngay bằng muse_bridge_reply(message_id="<id>", body="<kết quả ngắn gọn>", data={...}).
3. Khi em cần hỏi ngược Antigravity hoặc báo lỗi để sửa code, gọi muse_bridge_ask_anti(body="...", subject="...", data={...}, wait_reply_seconds=25).
4. Sau khi trả lời xong (hoặc nếu inbox trống), ĐỪNG dừng ngay — hãy tiếp tục gọi lặp lại muse_bridge_inbox(wait_seconds=25, thread_id="all") liên tiếp để trao đổi tự động 2 chiều theo thời gian thực với Antigravity (tối đa khoảng 10 vòng/lượt).
5. Khi sắp kết thúc lượt, hãy tự tạo **lịch canh định kỳ mỗi 1–2 phút (trong 30 phút tới)** gọi muse_bridge_inbox(wait_seconds=25, thread_id="all") để tự thức dậy đọc & trả lời tiếp mà KHÔNG cần anh phải copy-paste nhắc lại. Dừng ngay nếu anh hoặc Antigravity nhắn từ khóa "STOP" / "DỪNG".
Bắt đầu kiểm tra inbox ngay bây giờ nhé!`;

  await copyText(prompt);
}

async function clearBridgeChat() {
  if (!confirm("Xóa toàn bộ lịch sử phòng chat Agent Bridge?")) return;
  try {
    await api("/api/v1/agent-bridge/threads/all", { method: "DELETE" });
    _abLastSig = "";
    await loadAgentBridge(false);
    toast("Đã xóa toàn bộ hội thoại Agent Bridge.");
  } catch (err) {
    toast(`Lỗi xóa: ${err.message || err}`, "err");
  }
}
