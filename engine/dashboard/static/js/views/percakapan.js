import { h, replace, ago, waited, channelName, reasonName, statusOf, fmtClock, fmtDateTime, CHANNELS } from "../dom.js";
import { api } from "../api.js";
import { badge, confirmDialog, emptyState, errorState, loadingState, poll, toast } from "../ui.js";
import { liveIndicator } from "../live.js";

const STATUS_FILTERS = [
  ["all", "Semua"],
  ["waiting", "Menunggu balasanmu"],
  ["agent", "Kamu yang membalas"],
  ["bot", "Ditangani bot"],
  ["closed", "Ditutup"],
];

const matches = (filter, c) => ({
  all: true,
  waiting: c.status === "escalated" && c.awaiting_human,
  agent: c.status === "escalated" && !c.awaiting_human,
  bot: c.status === "active_bot",
  closed: c.status === "closed",
}[filter]);

export function mount(root, ctx) {
  let selected = ctx.params[0] ?? null;
  let filter = "all";
  let channel = "";
  let search = "";
  let rows = [];
  let loaded = false;
  const live = liveIndicator();

  const listBox = h("div", { class: "conv-scroll" });
  const threadBox = h("section", { class: "thread", "aria-label": "Isi percakapan" });
  const split = h("div", { class: "split", dataset: { view: selected ? "thread" : "list" } });

  const filterBar = h("div", { class: "seg", role: "group", "aria-label": "Filter status" },
    STATUS_FILTERS.map(([key, label]) => h("button", {
      type: "button", class: "seg-btn", "aria-pressed": String(key === filter), dataset: { key },
      onclick: () => { filter = key; syncFilters(); renderList(); },
    }, label)));
  const channelSelect = h("select", { class: "select", "aria-label": "Filter kanal", onchange: (e) => { channel = e.target.value; renderList(); } },
    h("option", { value: "" }, "Semua kanal"), Object.entries(CHANNELS).map(([k, v]) => h("option", { value: k }, v)));
  const searchInput = h("input", { class: "input", type: "search", placeholder: "Cari ID pengguna", "aria-label": "Cari ID pengguna",
    oninput: (e) => { search = e.target.value.trim().toLowerCase(); renderList(); } });

  function syncFilters() {
    for (const b of filterBar.children) b.setAttribute("aria-pressed", String(b.dataset.key === filter));
  }

  split.append(
    h("aside", { class: "conv-pane", "aria-label": "Daftar percakapan" },
      h("div", { class: "conv-tools" }, filterBar, h("div", { class: "conv-tools-row" }, channelSelect, searchInput), live.el),
      listBox),
    threadBox);
  replace(root, h("header", { class: "page-head" }, h("h1", {}, "Percakapan")), split);
  replace(listBox, loadingState());

  // ---------- daftar ----------

  async function loadList() {
    try {
      rows = await api("/conversations", { params: { status: "all", limit: 200 } });
      loaded = true;
      renderList();
      if (selected) updateThreadHeader();
      live.ok();
    } catch (err) {
      live.fail(err);
      if (!loaded) replace(listBox, errorState(err, () => listPoll.now()));
    }
  }

  function renderList() {
    if (!loaded) return;
    const visible = rows.filter((c) => matches(filter, c) && (!channel || c.channel === channel)
      && (!search || c.end_user_id.toLowerCase().includes(search)));
    if (!visible.length) {
      replace(listBox, rows.length
        ? emptyState("Tidak ada percakapan yang cocok.", "Ubah filter status, kanal, atau kata pencarian.")
        : emptyState("Belum ada percakapan.", "Percakapan muncul setelah pengguna mengirim pesan dan menyetujui persetujuan privasi lewat kanal yang terhubung."));
      return;
    }
    const waiting = visible.filter((c) => c.awaiting_human && c.status === "escalated");
    const rest = visible.filter((c) => !waiting.includes(c));
    replace(listBox,
      waiting.length ? h("h2", { class: "list-head list-head-attn" }, `Menunggu balasanmu (${waiting.length})`) : null,
      waiting.length ? h("ul", { class: "conv-list" }, waiting.map(row)) : null,
      rest.length && waiting.length ? h("h2", { class: "list-head" }, "Lainnya") : null,
      rest.length ? h("ul", { class: "conv-list" }, rest.map(row)) : null);
  }

  function row(c) {
    const who = c.end_user_id.split(":")[1] ?? c.end_user_id;
    const button = h("button", {
      type: "button", class: "conv-row", "aria-current": c.id === selected ? "true" : null,
      dataset: { waiting: c.awaiting_human && c.status === "escalated" ? "yes" : "no", id: c.id },
      onclick: () => select(c.id),
    },
      h("span", { class: "conv-top" },
        h("strong", { class: "conv-who" }, who),
        h("span", { class: "conv-time" }, ago(c.updated_at))),
      h("span", { class: "conv-sub" }, `${channelName(c.channel)} · ${c.client_name}`),
      h("span", { class: "conv-preview" }, c.last_message ? `${c.last_message.role === "user" ? "" : "Balasan: "}${c.last_message.content}` : "Belum ada pesan"),
      h("span", { class: "conv-state" }, statusOf(c)));
    return h("li", {}, button);
  }

  function select(id) {
    selected = id;
    history.replaceState(null, "", `#/percakapan/${id}`); // tanpa mount ulang halaman
    renderThread();
    renderList();
  }

  // ---------- utas ----------

  let messageIds = [];
  let msgPoll = null;
  const msgBox = h("ol", { class: "messages", tabindex: "0", "aria-label": "Pesan", "aria-live": "off" });
  const headBox = h("header", { class: "thread-head" });
  const footBox = h("footer", { class: "thread-foot" });

  function renderThread() {
    msgPoll?.stop();
    msgPoll = null;
    messageIds = [];
    split.dataset.view = selected ? "thread" : "list";
    if (!selected) {
      replace(threadBox, emptyState("Pilih percakapan di sebelah kiri.", "Percakapan yang menunggu balasanmu ada di bagian atas daftar."));
      return;
    }
    replace(threadBox, headBox, msgBox, footBox);
    replace(msgBox, h("li", {}, loadingState("Memuat pesan")));
    updateThreadHeader();
    msgPoll = poll(loadMessages, 3000);
  }

  const current = () => rows.find((c) => c.id === selected);

  function updateThreadHeader() {
    const c = current();
    if (!c) {
      replace(headBox, h("p", { class: "muted" }, loaded ? "Percakapan ini tidak ada di 200 percakapan terbaru." : ""));
      replace(footBox);
      return;
    }
    const who = c.end_user_id.split(":")[1] ?? c.end_user_id;
    const tone = c.status === "escalated" && c.awaiting_human ? "attn" : c.status === "active_bot" ? "ok" : "neutral";
    replace(headBox,
      h("a", { class: "back", href: "#/percakapan" }, "Kembali ke daftar"),
      h("div", { class: "thread-title" },
        h("h2", {}, `Pengguna ${who}`),
        badge(statusOf(c), tone)),
      h("p", { class: "muted" }, `${channelName(c.channel)} · ${c.client_name}${c.handover_reason ? ` · ${reasonName(c.handover_reason)}` : ""}`),
      h("div", { class: "thread-actions" }, actionsFor(c)),
      c.status === "closed" && c.session_summary ? h("p", { class: "summary" }, h("strong", {}, "Ringkasan sesi: "), c.session_summary) : null);
    renderComposer(c);
  }

  function actionsFor(c) {
    const out = [];
    if (c.status === "active_bot") {
      out.push(h("button", { type: "button", class: "btn btn-primary", onclick: () => act(c, "takeover") }, "Ambil alih dari bot"));
    }
    if (c.status === "escalated") {
      out.push(h("button", { type: "button", class: "btn btn-quiet", onclick: () => act(c, "resume_bot") }, "Kembalikan ke bot"));
    }
    if (c.status !== "closed") {
      out.push(h("button", { type: "button", class: "btn btn-quiet", onclick: () => act(c, "close") }, "Tutup sesi"));
    }
    return out;
  }

  async function act(c, action) {
    if (action === "close") {
      const ok = await confirmDialog({
        title: "Tutup sesi ini?",
        message: "Bot meringkas percakapan lalu sesi ditutup. Pesan berikutnya dari pengguna memulai sesi baru.",
        confirmLabel: "Tutup sesi",
      });
      if (!ok) return;
    }
    try {
      if (action === "takeover") await api(`/conversations/${c.id}/takeover`, { method: "POST" });
      else await api(`/conversations/${c.id}/resolve`, { method: "POST", json: { action } });
      toast({ takeover: "Percakapan diambil alih. Bot berhenti membalas.", resume_bot: "Percakapan dikembalikan ke bot.", close: "Sesi ditutup." }[action]);
      await loadList();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderComposer(c) {
    if (c.status === "closed") {
      replace(footBox, h("p", { class: "muted" }, "Sesi ini sudah ditutup. Pengguna yang mengirim pesan lagi akan memulai sesi baru."));
      return;
    }
    if (c.status === "active_bot") {
      replace(footBox, h("p", { class: "muted" }, "Bot sedang menjawab percakapan ini. Ambil alih untuk membalas sendiri."));
      return;
    }
    if (footBox.dataset.composer === c.id) return; // jangan hapus ketikan agen saat polling
    footBox.dataset.composer = c.id;
    const area = h("textarea", { class: "textarea", rows: 3, maxlength: 4000, "aria-label": "Balasanmu", placeholder: "Tulis balasan untuk pengguna" });
    const send = h("button", { type: "submit", class: "btn btn-primary" }, "Kirim balasan");
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const form = h("form", { class: "composer" }, area, h("div", { class: "composer-row" }, h("span", { class: "muted" }, "Ctrl+Enter untuk mengirim"), send), error);
    const submit = async () => {
      const text = area.value.trim();
      if (!text) { area.focus(); return; }
      send.disabled = true;
      error.hidden = true;
      try {
        await api(`/conversations/${c.id}/reply`, { method: "POST", json: { text } });
        area.value = "";
        await loadMessages();
        loadList();
      } catch (err) {
        error.textContent = `Pesan belum terkirim. ${err.message}`;
        error.hidden = false;
      } finally {
        send.disabled = false;
        area.focus();
      }
    };
    form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
    area.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); submit(); } });
    replace(footBox, form);
  }

  async function loadMessages() {
    const id = selected;
    try {
      const msgs = await api(`/conversations/${id}/messages`);
      if (id !== selected) return;
      const ids = msgs.map((m) => m.id);
      if (ids.join() === messageIds.join()) return;
      const nearBottom = msgBox.scrollHeight - msgBox.scrollTop - msgBox.clientHeight < 80;
      const fresh = messageIds.length === 0;
      replace(msgBox, msgs.length ? msgs.map(bubble) : h("li", {}, emptyState("Belum ada pesan di percakapan ini.")));
      messageIds = ids;
      if (fresh || nearBottom) msgBox.scrollTop = msgBox.scrollHeight;
    } catch (err) {
      if (!messageIds.length) replace(msgBox, h("li", {}, errorState(err, () => msgPoll?.now())));
    }
  }

  function bubble(m) {
    const kind = m.role === "user" ? "user" : m.source === "human" ? "human" : "bot";
    const who = kind === "user" ? "Pengguna" : kind === "human" ? "Kamu" : m.provider ? `Bot (${m.provider})` : "Bot";
    return h("li", { class: `msg msg-${kind}` },
      h("p", { class: "msg-meta" }, `${who} · ${fmtClock(m.created_at)}`),
      h("p", { class: "msg-text" }, m.content));
  }

  renderThread();
  const listPoll = poll(loadList, 4000);

  return () => { listPoll.stop(); msgPoll?.stop(); };
}
