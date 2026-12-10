import { h, svg, replace, num, waited, channelName, reasonName, fmtDateTime } from "../dom.js";
import { api } from "../api.js";
import { emptyState, errorState, loadingState, poll, section, table } from "../ui.js";
import { liveIndicator } from "../live.js";

const WINDOWS = [[1, "1 jam"], [6, "6 jam"], [24, "24 jam"], [168, "7 hari"]];

export function mount(root, ctx) {
  let hours = 24;
  let first = true;
  const live = liveIndicator();
  const queueBox = h("div");
  const factsBox = h("div");
  const chartBox = h("div");
  const channelsBox = h("div");
  const providersBox = h("div");
  const reasonsBox = h("div");

  const select = h("select", { class: "select", id: "window", "aria-label": "Rentang waktu" },
    WINDOWS.map(([v, label]) => h("option", { value: v, selected: v === hours }, label)));
  select.addEventListener("change", () => { hours = Number(select.value); poller.now(); });

  replace(root,
    h("header", { class: "page-head" },
      h("h1", {}, "Pantau"),
      h("div", { class: "head-tools" }, h("label", { class: "inline-field", for: "window" }, "Rentang", select), live.el)),
    section("Menunggu balasanmu", queueBox),
    factsBox,
    section("Pesan per jam", chartBox),
    h("div", { class: "cols" },
      section("Per kanal", channelsBox),
      section("Penyedia LLM yang menjawab", providersBox),
      section("Alasan eskalasi", reasonsBox)));
  queueBox.parentElement.querySelector("h2").id = "queue-title";
  chartBox.parentElement.querySelector("h2").id = "chart-title";

  replace(queueBox, loadingState());

  async function load() {
    try {
      const [summary, queue] = await Promise.all([
        api("/dashboard/summary", { params: { hours } }),
        api("/conversations", { params: { status: "escalated", limit: 50 } }),
      ]);
      renderQueue(queue.filter((c) => c.awaiting_human), queue.filter((c) => !c.awaiting_human));
      renderFacts(summary);
      renderChart(summary);
      renderChannels(summary);
      renderProviders(summary);
      renderReasons(summary);
      live.ok();
      first = false;
    } catch (err) {
      live.fail(err);
      if (first) replace(queueBox, errorState(err, () => poller.now()));
    }
  }

  function renderQueue(waiting, handled) {
    if (!waiting.length) {
      replace(queueBox, emptyState(
        "Tidak ada percakapan yang menunggu balasanmu.",
        handled.length
          ? `${handled.length} percakapan sedang kamu tangani.`
          : "Bot menangani semuanya. Percakapan muncul di sini saat pengguna minta bicara langsung, mengirim keluhan hukum, atau bot gagal paham berulang, sesuai tab Batasan."));
      return;
    }
    const now = Date.now();
    replace(queueBox, h("ul", { class: "queue", "aria-labelledby": "queue-title" }, waiting.map((c) =>
      h("li", {}, h("a", { class: "queue-row", href: `#/percakapan/${c.id}` },
        h("span", { class: "queue-main" },
          h("strong", {}, c.end_user_id.split(":")[1] ?? c.end_user_id),
          h("span", { class: "muted" }, ` ${channelName(c.channel)} · ${c.client_name}`)),
        h("span", { class: "queue-preview" }, c.last_message ? c.last_message.content : ""),
        h("span", { class: "queue-meta" },
          h("span", { class: "queue-wait" }, `menunggu ${waited(c.waiting_since ?? c.updated_at, now)}`),
          h("span", { class: "muted" }, reasonName(c.handover_reason))))))));
  }

  function renderFacts(s) {
    const convs = s.conversations;
    const windowLabel = `dalam ${WINDOWS.find(([v]) => v === s.window_hours)?.[1] ?? `${s.window_hours} jam`}`;
    const fact = (term, value, note) => h("div", { class: "fact" },
      h("dt", {}, term), h("dd", {}, h("span", { class: "fact-num" }, num(value)), note ? h("span", { class: "muted" }, ` ${note}`) : null));
    replace(factsBox, h("dl", { class: "facts" },
      fact("Ditangani bot", convs.active_bot, "percakapan aktif"),
      fact("Kamu yang pegang", convs.escalated, "menunggu atau sudah kamu balas"),
      fact("Pesan masuk", s.messages.incoming, windowLabel),
      fact("Balasan bot", s.messages.bot, windowLabel),
      fact("Balasanmu", s.messages.human, windowLabel),
      fact("Token LLM", s.messages.tokens, windowLabel)),
    s.truncated ? h("p", { class: "muted" }, "Rentang ini punya sangat banyak pesan; hitungan dibatasi 100.000 pesan terbaru.") : null);
  }

  function renderChart(s) {
    const daily = s.bucket_hours === 24;
    document.getElementById("chart-title").textContent = `Pesan per ${daily ? "hari" : "jam"}, ${WINDOWS.find(([v]) => v === s.window_hours)?.[1] ?? ""} terakhir`;
    const total = s.series.reduce((n, b) => n + b.user + b.bot + b.human, 0);
    if (!total) {
      replace(chartBox, emptyState("Belum ada pesan di rentang ini.", "Grafik muncul setelah ada percakapan masuk lewat salah satu kanal."));
      return;
    }
    const W = 720, H = 190, padL = 34, padB = 22, padT = 8, n = s.series.length;
    const max = Math.max(...s.series.map((b) => b.user + b.bot + b.human), 1);
    const step = niceStep(max);
    const top = Math.ceil(max / step) * step;
    const bw = (W - padL) / n;
    const y = (v) => padT + (H - padT - padB) * (1 - v / top);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img",
      "aria-label": `Diagram batang bertumpuk, ${total} pesan dalam ${n} ${daily ? "hari" : "jam"}. Data lengkap ada di tabel di bawahnya.` });
    for (let v = 0; v <= top; v += step) {
      g.append(svg("line", { x1: padL, x2: W, y1: y(v), y2: y(v), class: "grid" }),
        svg("text", { x: padL - 6, y: y(v) + 4, class: "axis", "text-anchor": "end" }, num(v)));
    }
    s.series.forEach((b, i) => {
      let acc = 0;
      for (const kind of ["user", "bot", "human"]) {
        if (!b[kind]) continue;
        const y0 = y(acc + b[kind]), y1 = y(acc);
        g.append(svg("rect", { x: padL + i * bw + 1.5, width: Math.max(bw - 3, 1), y: y0, height: Math.max(y1 - y0, 0.5), class: `bar bar-${kind}` },
          svg("title", {}, `${labelFor(b.t, daily)}: ${kind === "user" ? "masuk" : kind === "bot" ? "bot" : "kamu"} ${b[kind]}`)));
        acc += b[kind];
      }
      if (i % Math.ceil(n / 8) === 0) g.append(svg("text", { x: padL + i * bw + bw / 2, y: H - 6, class: "axis", "text-anchor": "middle" }, labelFor(b.t, daily)));
    });
    replace(chartBox,
      h("ul", { class: "legend" },
        legend("user", "Pesan masuk"), legend("bot", "Balasan bot"), legend("human", "Balasanmu")),
      g,
      h("details", { class: "data-details" }, h("summary", {}, "Lihat sebagai tabel"),
        table([daily ? "Hari" : "Jam", { label: "Masuk", num: true }, { label: "Bot", num: true }, { label: "Kamu", num: true }],
          s.series.filter((b) => b.user + b.bot + b.human).map((b) =>
            h("tr", {}, h("td", {}, fmtDateTime(b.t)), h("td", { class: "num" }, num(b.user)), h("td", { class: "num" }, num(b.bot)), h("td", { class: "num" }, num(b.human)))),
          "Jumlah pesan per rentang waktu")));
  }

  function legend(kind, text) {
    return h("li", {}, h("span", { class: `swatch swatch-${kind}`, "aria-hidden": "true" }), text);
  }

  function renderChannels(s) {
    if (!s.channels.length) {
      replace(channelsBox, emptyState("Belum ada percakapan.", "Hubungkan kanal di menu Profil, lalu kirim pesan uji dari akun nyata."));
      return;
    }
    replace(channelsBox, table(["Kanal", { label: "Percakapan", num: true }, { label: "Masuk", num: true }, { label: "Balasan", num: true }],
      s.channels.map((c) => h("tr", {}, h("th", { scope: "row" }, channelName(c.channel)),
        h("td", { class: "num" }, num(c.conversations)), h("td", { class: "num" }, num(c.incoming)), h("td", { class: "num" }, num(c.replies)))),
      "Aktivitas per kanal"));
  }

  function renderProviders(s) {
    if (!s.providers.length) {
      replace(providersBox, emptyState("Belum ada balasan dari LLM.", "Balasan statis (persetujuan, penolakan topik, eskalasi) tidak memakai LLM."));
      return;
    }
    const total = s.providers.reduce((n, p) => n + p.replies, 0);
    const primary = s.providers[0];
    replace(providersBox,
      table(["Penyedia", { label: "Balasan", num: true }, { label: "Porsi", num: true }],
        s.providers.map((p) => h("tr", {}, h("th", { scope: "row" }, p.name), h("td", { class: "num" }, num(p.replies)),
          h("td", { class: "num" }, `${Math.round((p.replies / total) * 100)}%`))), "Penyedia LLM"),
      s.providers.length > 1
        ? h("p", { class: "note-attn" }, `Cadangan ikut menjawab ${num(total - primary.replies)} dari ${num(total)} balasan. Periksa kuota penyedia utama di menu Sistem.`)
        : null);
  }

  function renderReasons(s) {
    if (!s.handover_reasons.length) {
      replace(reasonsBox, emptyState("Tidak ada eskalasi di rentang ini."));
      return;
    }
    replace(reasonsBox, table(["Alasan", { label: "Jumlah", num: true }],
      s.handover_reasons.map((r) => h("tr", {}, h("th", { scope: "row" }, reasonName(r.reason)), h("td", { class: "num" }, num(r.count)))), "Alasan eskalasi"));
  }

  const poller = poll(load, 5000);
  return () => poller.stop();
}

function niceStep(max) {
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  for (const m of [1, 2, 5, 10]) if (m * mag >= raw) return Math.max(1, m * mag);
  return Math.max(1, mag);
}

function labelFor(iso, daily) {
  const d = new Date(iso);
  return daily ? d.toLocaleDateString("id-ID", { day: "numeric", month: "short" }) : d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
}
