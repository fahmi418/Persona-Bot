import { h, replace, num, lines, channelName, CHANNELS, fmtDateTime, debounce } from "../dom.js";
import { api } from "../api.js";
import {
  badge, confirmDialog, copyButton, emptyState, errorState, field, loadingState, openDialog, poll, section, table, toast,
} from "../ui.js";

const TABS = [["gaya", "Gaya persona"], ["persona", "Batasan"], ["kanal", "Kanal"], ["pengetahuan", "Bahan referensi"], ["data", "Data dan hapus"]];

const CREDENTIALS = {
  telegram: [["bot_token", "Token bot (dari @BotFather)", true]],
  whatsapp_baileys: [],
  instagram: [["access_token", "Access token Instagram", true], ["ig_id", "ID akun Instagram (wajib bila token diawali EAA)", false], ["app_secret", "App secret (opsional, bila memakai Meta App sendiri)", true]],
  messenger: [["access_token", "Page access token", true], ["app_secret", "App secret (opsional)", true]],
  whatsapp: [["access_token", "Access token WhatsApp Cloud API", true], ["phone_number_id", "Phone number ID", false], ["app_secret", "App secret (opsional)", true]],
  web: [],
};

export function mount(root, ctx) {
  let clients = [];
  let selected = ctx.params[0] ?? null;
  let tab = TABS.some(([k]) => k === ctx.params[1]) ? ctx.params[1] : "gaya";
  let detail = null;

  const listBox = h("div", { class: "client-list-box" });
  const detailBox = h("section", { class: "client-detail", "aria-live": "polite" });
  const split = h("div", { class: "split split-clients", dataset: { view: selected ? "thread" : "list" } });
  split.append(
    h("aside", { class: "conv-pane", "aria-label": "Daftar profil" },
      h("div", { class: "conv-tools" },
        h("button", { type: "button", class: "btn btn-primary", onclick: newClientDialog }, "Tambah profil")),
      listBox),
    detailBox);
  replace(root, h("header", { class: "page-head" }, h("h1", {}, "Profil")), split);

  // ---------- daftar ----------

  async function loadClients(keepDetail = false) {
    try {
      clients = await api("/clients");
      renderClients();
      if (selected && !keepDetail) await loadDetail();
      else if (!selected) renderDetail();
    } catch (err) {
      replace(listBox, errorState(err, () => loadClients()));
    }
  }

  function renderClients() {
    if (!clients.length) {
      replace(listBox, emptyState("Belum ada profil.", "Tambah profil dengan nama orang yang gayanya ingin ditiru, lalu isi gaya bicara dan sambungkan kanal."));
      return;
    }
    replace(listBox, h("ul", { class: "conv-list" }, clients.map((c) => h("li", {},
      h("button", {
        type: "button", class: "conv-row", "aria-current": c.id === selected ? "true" : null,
        dataset: { waiting: c.conversations.escalated ? "yes" : "no" },
        onclick: () => choose(c.id),
      },
        h("span", { class: "conv-top" }, h("strong", { class: "conv-who" }, c.company_name)),
        h("span", { class: "conv-sub" }, c.persona_name ? `Persona ${c.persona_name}` : "Belum ada persona"),
        h("span", { class: "conv-preview" },
          `${c.channels.length} kanal · ${c.knowledge_documents} dokumen pengetahuan`),
        h("span", { class: "conv-state" },
          `${num(c.conversations.active_bot)} oleh bot · ${num(c.conversations.escalated)} eskalasi`))))));
  }

  function choose(id) {
    selected = id;
    tab = "gaya";
    history.replaceState(null, "", `#/klien/${id}/${tab}`);
    renderClients();
    loadDetail();
  }

  async function loadDetail() {
    replace(detailBox, loadingState());
    split.dataset.view = "thread";
    try {
      detail = await api(`/clients/${selected}`);
      renderDetail();
    } catch (err) {
      replace(detailBox, errorState(err, loadDetail));
    }
  }

  function renderDetail() {
    split.dataset.view = selected ? "thread" : "list";
    if (!selected || !detail) {
      replace(detailBox, emptyState("Pilih profil di sebelah kiri.", "Atau tambah profil baru dengan tombol di atas daftar."));
      return;
    }
    const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Pengaturan profil" },
      TABS.map(([key, label]) => h("button", {
        type: "button", role: "tab", id: `tab-${key}`, class: "tab", "aria-selected": String(key === tab), "aria-controls": "tabpanel",
        tabindex: key === tab ? "0" : "-1",
        onclick: () => { tab = key; history.replaceState(null, "", `#/klien/${selected}/${tab}`); renderDetail(); },
        onkeydown: (e) => tabKeys(e, key),
      }, label)));
    const panel = h("div", { id: "tabpanel", role: "tabpanel", "aria-labelledby": `tab-${tab}`, class: "tabpanel" });
    replace(detailBox,
      h("a", { class: "back", href: "#/klien" }, "Kembali ke daftar profil"),
      h("header", { class: "detail-head" },
        h("h2", {}, detail.company_name),
        detail.contact_email.endsWith("@profil.lokal") ? null
          : h("p", { class: "muted" }, `${detail.contact_person} · ${detail.contact_email}${detail.industry ? ` · ${detail.industry}` : ""}`)),
      tabs, panel);
    ({ gaya: styleTab, persona: personaTab, kanal: channelsTab, pengetahuan: knowledgeTab, data: dataTab })[tab](panel);
  }

  function tabKeys(event, key) {
    const keys = TABS.map(([k]) => k);
    const i = keys.indexOf(key);
    const next = { ArrowRight: keys[(i + 1) % keys.length], ArrowLeft: keys[(i - 1 + keys.length) % keys.length], Home: keys[0], End: keys[keys.length - 1] }[event.key];
    if (!next) return;
    event.preventDefault();
    tab = next;
    history.replaceState(null, "", `#/klien/${selected}/${tab}`);
    renderDetail();
    document.getElementById(`tab-${next}`)?.focus();
  }

  // ---------- profil baru ----------

  function newClientDialog() {
    const name = h("input", { class: "input", type: "text", autocomplete: "off", maxlength: 100 });
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const fail = (message) => { error.textContent = message; error.hidden = false; return false; };
    openDialog({
      title: "Tambah profil",
      body: [field("Nama orang yang ditiru", name, "Boleh namamu sendiri atau orang lain."), error],
      actions: [
        { label: "Batal", kind: "quiet" },
        {
          label: "Buat profil", kind: "primary", keepOpen: true,
          onClick: async () => {
            error.hidden = true;
            if (!name.value.trim()) { name.focus(); return fail("Nama orang yang ditiru wajib diisi."); }
            try {
              const { client_id: id } = await api("/clients", { method: "POST", json: { company_name: name.value.trim() } });
              toast("Profil dibuat.");
              selected = id;
              tab = "gaya";
              history.replaceState(null, "", `#/klien/${id}/gaya`);
              await loadClients();
              document.querySelector("dialog")?.close();
              return false;
            } catch (err) {
              return fail(err.message);
            }
          },
        },
      ],
    });
    name.focus();
  }

  // ---------- simpan intake (dipakai dua tab) ----------

  const EMPTY_INTAKE = { persona_name: "", primary_goal: "", tone_style: "", keywords: [], dos_and_donts: { dos: [], donts: [] }, off_limit_topics: [], handover_triggers: {}, channels: [], clone_profile: null };

  /** Gabungkan perubahan dengan intake tersimpan lalu simpan sebagai versi baru. */
  async function saveIntake(patch) {
    const base = { ...EMPTY_INTAKE, ...(detail.intake ?? {}) };
    const merged = { ...base, ...patch };
    await api("/intake/submit", {
      method: "POST",
      json: {
        client_id: detail.id,
        persona_name: merged.persona_name,
        primary_goal: merged.primary_goal,
        tone_style: merged.tone_style,
        keywords: merged.keywords,
        dos_and_donts: merged.dos_and_donts,
        off_limit_topics: merged.off_limit_topics,
        handover_triggers: merged.handover_triggers,
        channels: merged.channels,
        clone_profile: merged.clone_profile,
      },
    });
    await loadClients();
  }

  // ---------- tab gaya persona (template AI Clone) ----------

  const EMOJI_OPTIONS = [["", "Ikuti gaya bahasa di tab Aturan"], ["none", "Tanpa emoji"], ["rare", "Jarang"], ["moderate", "Secukupnya"], ["often", "Sering"]];
  const MAX_EXAMPLES = 8;

  function styleTab(panel) {
    const saved = detail.intake ?? EMPTY_INTAKE;
    const c = saved.clone_profile ?? {};
    const text = (value, placeholder) => h("input", { class: "input", type: "text", value: value ?? "", placeholder });
    const area = (value, rows, placeholder) => h("textarea", { class: "textarea", rows, placeholder }, value ?? "");
    const f = {
      owner: text(c.owner_name || (detail.intake ? "" : detail.company_name), "Nama orang yang gaya bicaranya ditiru"),
      persona: text(saved.persona_name, "Nama panggilan asisten, kosongkan untuk memakai nama di atas"),
      profession: text(c.profession, "Contoh: Software Engineer / Content Creator / Pengusaha"),
      expertise: text(c.expertise, "Contoh: Web Development, Marketing, AI Product Design"),
      principles: area(c.principles, 2, "Contoh: Praktis, efisien, to-the-point, mengutamakan data tapi tetap empatik"),
      experience: area(c.experience, 3, "Contoh: 5 tahun di bidang UX, suka membaca buku filsafat stoikisme"),
      formality: h("select", { class: "select select-full" },
        [["", "Pilih tingkat formalitas"], ["Santai", "Santai"], ["Semi-formal", "Semi-formal"], ["Formal", "Formal"]]
          .map(([v, l]) => h("option", { value: v, selected: v === (c.formality ?? "") }, l))),
      sentence: text(c.sentence_length, "Contoh: Ringkas, kalimat pendek beritme, tidak berbelit-belit"),
      quirks: area((c.quirks ?? []).join("\n"), 3, 'Satu per baris. Contoh: Jujur ya...'),
      emoji: h("select", { class: "select select-full" }, EMOJI_OPTIONS.map(([v, l]) => h("option", { value: v, selected: v === (c.emoji_usage ?? "") }, l))),
      emojiNote: text(c.emoji_note, "Catatan tambahan, mis. suka pakai tanda kurung untuk catatan sampingan"),
      language: text(c.language, "Contoh: Bahasa Indonesia santai campuran istilah Inggris teknis"),
      dos: area((saved.dos_and_donts.dos ?? []).join("\n"), 4, "Satu per baris. Contoh: Berikan jawaban yang solutif dan langsung ke poin utama"),
      donts: area((saved.dos_and_donts.donts ?? []).join("\n"), 4, 'Satu per baris. Contoh: JANGAN memakai bahasa kaku khas robot'),
    };
    let examples = (c.examples ?? []).map((e) => ({ ...e }));
    const examplesBox = h("div", { class: "examples" });
    const addExample = h("button", { type: "button", class: "btn btn-quiet" }, "Tambah contoh percakapan");
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const save = h("button", { type: "submit", class: "btn btn-primary" }, "Simpan gaya persona");
    const preview = h("pre", { class: "code", "aria-label": "Pratinjau System Prompt" });
    const previewMeta = h("p", { class: "muted", "aria-live": "polite" });

    function readExamples() {
      examples = [...examplesBox.querySelectorAll(".example")].map((box) => ({
        user: box.querySelector("[data-role=user]").value, assistant: box.querySelector("[data-role=assistant]").value,
      }));
    }
    function renderExamples() {
      replace(examplesBox, examples.length
        ? examples.map((ex, i) => h("fieldset", { class: "example" },
          h("legend", {}, `Contoh ${i + 1}`),
          field("Pengguna bertanya", h("textarea", { class: "textarea", rows: 2, maxlength: 1000, dataset: { role: "user" }, placeholder: "Contoh: Bagaimana cara mengatasi burnout saat kerja?" }, ex.user)),
          field("Asisten menjawab (persis seperti gaya aslinya)", h("textarea", { class: "textarea", rows: 3, maxlength: 2000, dataset: { role: "assistant" } }, ex.assistant)),
          h("button", { type: "button", class: "btn btn-quiet btn-small", onclick: () => { readExamples(); examples.splice(i, 1); renderExamples(); refresh(); } }, "Hapus contoh")))
        : h("p", { class: "muted" }, "Belum ada contoh. Contoh percakapan paling kuat mengarahkan gaya bicara; tambahkan 2 sampai 4."));
      addExample.disabled = examples.length >= MAX_EXAMPLES;
    }
    addExample.addEventListener("click", () => { readExamples(); examples.push({ user: "", assistant: "" }); renderExamples(); examplesBox.querySelector(".example:last-child textarea")?.focus(); });

    const lineList = (el) => lines(el.value);
    function buildProfile() {
      readExamples();
      return {
        owner_name: f.owner.value.trim(), profession: f.profession.value.trim(), expertise: f.expertise.value.trim(),
        principles: f.principles.value.trim(), experience: f.experience.value.trim(), formality: f.formality.value,
        sentence_length: f.sentence.value.trim(), quirks: lineList(f.quirks), emoji_usage: f.emoji.value,
        emoji_note: f.emojiNote.value.trim(), language: f.language.value.trim(),
        examples: examples.map((e) => ({ user: e.user.trim(), assistant: e.assistant.trim() })).filter((e) => e.user || e.assistant),
      };
    }

    let seq = 0;
    const refresh = debounce(async () => {
      const mine = ++seq;
      const profile = buildProfile();
      try {
        const res = await api(`/clients/${detail.id}/system-prompt/preview`, {
          method: "POST",
          json: {
            persona_name: f.persona.value.trim() || profile.owner_name || saved.persona_name, primary_goal: saved.primary_goal, tone_style: saved.tone_style,
            keywords: saved.keywords, dos_and_donts: { dos: lineList(f.dos), donts: lineList(f.donts) },
            off_limit_topics: saved.off_limit_topics, clone_profile: profile.owner_name ? profile : null,
          },
        });
        if (mine !== seq) return;
        preview.textContent = res.system_prompt;
        previewMeta.textContent = res.template === "clone"
          ? `Template AI Clone, ${num(res.characters)} karakter (sekitar ${num(Math.round(res.characters / 4))} token).`
          : "Nama orang yang ditiru belum diisi, jadi yang tampil masih template bawaan. Isi nama untuk memakai template AI Clone.";
      } catch (err) {
        if (mine === seq) previewMeta.textContent = `Pratinjau gagal: ${err.message}`;
      }
    }, 350);

    const form = h("form", { class: "form", novalidate: true },
      !detail.intake ? h("p", { class: "note-attn" }, "Profil ini belum punya persona. Isi nama dan gaya bicaranya lalu simpan; bot langsung aktif.") : null,
      h("fieldset", { class: "fieldset" }, h("legend", {}, "Role dan identitas"),
        field("Nama yang ditiru", f.owner, 'Muncul sebagai "AI Clone / Asisten Digital dari ..." di prompt. Wajib.'),
        field("Nama asisten", f.persona)),
      h("fieldset", { class: "fieldset" }, h("legend", {}, "Profil dan latar belakang"),
        field("Profesi atau fokus", f.profession), field("Bidang keahlian", f.expertise),
        field("Nilai dan prinsip utama", f.principles), field("Pengalaman kunci", f.experience)),
      h("fieldset", { class: "fieldset" }, h("legend", {}, "Tone of voice dan gaya bahasa"),
        field("Tingkat formalitas", f.formality), field("Panjang kalimat", f.sentence),
        field("Kata atau frasa khas", f.quirks), field("Penggunaan emoji", f.emoji,
          "Pilihan ini membatasi jumlah emoji per balasan, dan dipaksakan oleh engine, bukan hanya diminta ke model."),
        field("Catatan emoji dan tanda baca", f.emojiNote), field("Bahasa", f.language)),
      h("fieldset", { class: "fieldset" }, h("legend", {}, "Aturan interaksi"),
        h("p", { class: "muted" }, "Menyimpan tab ini tidak menghapus isi tab Batasan, dan sebaliknya."),
        field("DO", f.dos), field("DON'T", f.donts)),
      h("fieldset", { class: "fieldset" }, h("legend", {}, "Contoh percakapan (few-shot)"), examplesBox, h("div", { class: "toolbar" }, addExample)),
      error,
      h("div", { class: "form-actions" }, save,
        h("button", { type: "button", class: "btn btn-quiet", disabled: !c.owner_name, onclick: resetProfile }, "Kembali ke template bawaan")));

    form.addEventListener("input", refresh);
    form.addEventListener("change", refresh);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      error.hidden = true;
      const profile = buildProfile();
      const fail = (message) => { error.textContent = message; error.hidden = false; };
      if (!profile.owner_name) { f.owner.focus(); return fail("Nama yang ditiru wajib diisi."); }
      const half = examples.findIndex((e) => Boolean(e.user.trim()) !== Boolean(e.assistant.trim()));
      if (half >= 0) return fail(`Contoh ${half + 1} belum lengkap: isi pertanyaan dan jawabannya, atau hapus contoh itu.`);
      save.disabled = true;
      try {
        await saveIntake({
          persona_name: f.persona.value.trim() || profile.owner_name,
          primary_goal: saved.primary_goal || "Asisten digital",
          tone_style: saved.tone_style || profile.formality || "Santai",
          dos_and_donts: { dos: lineList(f.dos), donts: lineList(f.donts) },
          clone_profile: profile,
        });
        toast("Gaya persona tersimpan. Berlaku untuk pesan berikutnya.");
      } catch (err) {
        fail(err.message);
      } finally {
        save.disabled = false;
      }
    });

    async function resetProfile() {
      const ok = await confirmDialog({
        title: "Kembali ke template bawaan?",
        message: "Profil gaya dan contoh percakapan dihapus. Bot memakai template bawaan yang generik. Batasan topik dan aturan pengambilalihan tidak berubah.",
        confirmLabel: "Hapus profil gaya", danger: true,
      });
      if (!ok) return;
      try { await saveIntake({ clone_profile: null }); toast("Kembali ke template bawaan."); } catch (err) { toast(err.message, "error"); }
    }

    renderExamples();
    replace(panel, h("div", { class: "persona-layout" },
      form,
      h("aside", { class: "preview", "aria-label": "Pratinjau" },
        h("h3", {}, "Pratinjau System Prompt"),
        previewMeta, preview,
        h("p", { class: "muted" }, "Ini isi prompt yang disusun dari isian di samping. Bot menambahkan aturan operasional, aturan emoji, dan bahan referensi di belakangnya saat menjawab."))));
    refresh();
  }

  // ---------- tab batasan ----------

  function personaTab(panel) {
    const i = { ...EMPTY_INTAKE, ...(detail.intake ?? {}) };
    const t = i.handover_triggers ?? {};
    const f = {
      off: h("textarea", { class: "textarea", rows: 5, placeholder: "Satu per baris. Contoh: Politik" }, (i.off_limit_topics ?? []).join("\n")),
      human: h("input", { type: "checkbox", checked: !!t.on_user_request }),
      legal: h("input", { type: "checkbox", checked: !!t.on_legal_complaint }),
      lead: h("input", { type: "checkbox", checked: !!t.on_lead_complete }),
      fails: h("input", { class: "input input-short", type: "number", min: 0, max: 10, value: t.on_repeat_failure_count ?? 0, "aria-label": "Jumlah gagal paham berturut-turut" }),
    };
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const save = h("button", { type: "submit", class: "btn btn-primary" }, "Simpan batasan");
    const form = h("form", { class: "form narrow", novalidate: true },
      !detail.intake ? h("p", { class: "note-attn" }, "Profil ini belum punya persona. Isi dan simpan tab Gaya persona dulu, baru batasan bisa disimpan.") : null,
      field("Topik yang tidak boleh dibahas", f.off, "Satu per baris. Bot menolak dengan sopan. Dicocokkan per frasa persis, dan bot juga diminta menolaknya lewat prompt."),
      h("fieldset", { class: "fieldset" }, h("legend", {}, "Kapan bot berhenti menjawab supaya kamu bisa mengambil alih"),
        h("label", { class: "check" }, f.human, "Pengguna minta bicara langsung dengan orangnya"),
        h("label", { class: "check" }, f.legal, "Pesan bernada keluhan hukum atau sangat marah"),
        h("label", { class: "check" }, f.lead, "Kebutuhan klien sudah lengkap dan siap diproses"),
        h("label", { class: "check" }, "Bot gagal paham berturut-turut: ", f.fails, h("span", { class: "muted" }, " kali (0 = nonaktif)")),
        h("p", { class: "muted" }, "Setelah bot berhenti, kamu membalas dari menu Percakapan. Tanpa centang apa pun, bot selalu menjawab sendiri. Kamu juga bisa mengambil alih percakapan kapan saja dari sana.")),
      error,
      h("div", { class: "form-actions" }, save));

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      error.hidden = true;
      if (!detail.intake) {
        error.textContent = "Isi dan simpan tab Gaya persona dulu.";
        error.hidden = false;
        return;
      }
      save.disabled = true;
      try {
        await saveIntake({
          off_limit_topics: lines(f.off.value),
          handover_triggers: {
            ...t,
            on_user_request: f.human.checked, on_legal_complaint: f.legal.checked, on_lead_complete: f.lead.checked,
            on_repeat_failure_count: Number(f.fails.value) || 0,
          },
        });
        toast("Batasan tersimpan. Berlaku untuk pesan berikutnya.");
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
      } finally {
        save.disabled = false;
      }
    });
    replace(panel, form);
  }

  // ---------- tab kanal ----------

  function channelsTab(panel) {
    const list = detail.channels.length
      ? table(["Kanal", "Akun", "Status", ""], detail.channels.map((c) => h("tr", {},
        h("th", { scope: "row" }, channelName(c.channel)),
        h("td", {}, h("span", {}, c.label || "-"), h("br"), h("code", { class: "mono" }, c.external_id)),
        h("td", {}, badge(c.is_active ? "Aktif" : "Dijeda", c.is_active ? "ok" : "attn")),
        h("td", {}, h("div", { class: "row-actions" },
          h("button", { type: "button", class: "btn btn-quiet btn-small", onclick: () => toggleChannel(c) }, c.is_active ? "Jeda bot" : "Aktifkan"),
          h("button", { type: "button", class: "btn btn-quiet btn-small", onclick: () => disconnect(c) }, "Putuskan"))))), "Kanal terhubung")
      : emptyState("Belum ada kanal.", "Tanpa kanal, bot tidak menerima pesan dari siapa pun. Hubungkan Telegram, Instagram, WhatsApp, Messenger, atau web widget.");
    replace(panel,
      h("div", { class: "toolbar" }, h("button", { type: "button", class: "btn btn-primary", onclick: connectDialog }, "Hubungkan kanal")),
      list,
      h("p", { class: "muted" }, "Menjeda kanal membuat bot berhenti membalas dan webhook-nya ditolak. Percakapan yang sudah ada tetap tersimpan."));
  }

  async function toggleChannel(c) {
    try {
      await api(`/clients/${detail.id}/channels/${c.id}`, { method: "PATCH", json: { is_active: !c.is_active } });
      toast(c.is_active ? "Kanal dijeda." : "Kanal diaktifkan.");
      await loadClients();
    } catch (err) { toast(err.message, "error"); }
  }

  async function disconnect(c) {
    const ok = await confirmDialog({
      title: `Putuskan ${channelName(c.channel)}?`,
      message: "Akun kanal dihapus dari engine beserta kredensialnya. Percakapan lama tetap tersimpan, tetapi tidak bisa dibalas lewat kanal ini lagi.",
      confirmLabel: "Putuskan kanal", danger: true,
    });
    if (!ok) return;
    try {
      await api(`/clients/${detail.id}/channels/${c.id}`, { method: "DELETE" });
      toast("Kanal diputuskan.");
      await loadClients();
    } catch (err) { toast(err.message, "error"); }
  }

  function connectDialog() {
    const kind = h("select", { class: "select", id: "kind" }, Object.entries(CHANNELS).map(([k, v]) => h("option", { value: k }, v)));
    const fieldsBox = h("div", { class: "form" });
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const hint = h("p", { class: "muted" });
    const inputs = {};
    const renderFields = () => {
      for (const k of Object.keys(inputs)) delete inputs[k];
      replace(fieldsBox, (CREDENTIALS[kind.value] ?? []).map(([key, label, secret]) => {
        inputs[key] = h("input", { class: "input", type: secret ? "password" : "text", autocomplete: "off", spellcheck: "false" });
        return field(label, inputs[key]);
      }), kind.value === "web" ? h("p", { class: "muted" }, "Web widget tidak butuh kredensial. Engine membuat kunci widget publik.")
        : kind.value === "whatsapp_baileys" ? h("p", { class: "muted" }, "Tidak butuh token. Kanal dibuat lalu QR WhatsApp muncul untuk dipindai dari ponsel.") : null);
      hint.textContent = kind.value === "whatsapp_baileys"
        ? "Sesi WhatsApp dijalankan oleh wa-bridge (Baileys). Nomor yang tertaut akan membalas lewat persona ini."
        : "Kredensial dicek ke platform sebelum disimpan, lalu dienkripsi bila ENCRYPTION_KEY terisi.";
    };
    kind.addEventListener("change", renderFields);
    renderFields();
    const body = h("div", {}, field("Jenis kanal", kind), fieldsBox, error, hint);
    openDialog({
      title: "Hubungkan kanal", wide: true, body,
      actions: [
        { label: "Batal", kind: "quiet" },
        {
          label: "Periksa dan hubungkan", kind: "primary", keepOpen: true,
          onClick: async () => {
            error.hidden = true;
            const credentials = Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()]).filter(([, v]) => v));
            try {
              const res = await api(`/clients/${detail.id}/channels`, { method: "POST", json: { channel: kind.value, credentials } });
              await loadClients();
              replace(body, connectedPanel(res));
              document.querySelector("dialog .dialog-actions")?.remove();
              return false;
            } catch (err) {
              error.textContent = err.message;
              error.hidden = false;
              return false;
            }
          },
        },
      ],
    });
  }

  function connectedPanel(res) {
    const rows = [h("p", {}, h("strong", {}, `${channelName(res.channel)} terhubung.`), ` ${res.label || ""}`)];
    const origin = location.origin;
    if (res.webhook) {
      rows.push(res.webhook.registered
        ? h("p", {}, "Webhook Telegram sudah didaftarkan otomatis.")
        : h("p", { class: "note-attn" }, res.webhook.error ? `Webhook gagal didaftarkan: ${res.webhook.error}` : res.webhook.hint));
      if (res.webhook.url) rows.push(copyRow("URL webhook", res.webhook.url));
    }
    if (res.meta_webhook) {
      rows.push(h("p", {}, "Daftarkan di dashboard Meta App (Webhooks), lalu subscribe field berikut."),
        copyRow("Callback URL", res.meta_webhook.callback_url.startsWith("http") ? res.meta_webhook.callback_url : `${origin}${res.meta_webhook.callback_url}`),
        h("p", {}, `Verify token: isi sama dengan META_VERIFY_TOKEN di .env. Field: ${res.meta_webhook.subscribe_fields.join(", ")}.`));
    }
    if (res.web) {
      rows.push(copyRow("Kunci widget", res.external_id), copyRow("Config", `${origin}${res.web.config}`),
        copyRow("Persetujuan", `${origin}${res.web.consent}`), copyRow("Chat", `${origin}${res.web.chat}`),
        h("p", { class: "muted" }, "Set CORS_ORIGINS di .env ke domain situs yang menampilkan widget agar browser boleh memanggil endpoint ini."));
    }
    if (res.whatsapp) rows.push(whatsappPanel(res));
    return h("div", { class: "connected" }, rows);
  }

  function whatsappPanel(res) {
    const initial = res.whatsapp ?? {};
    const labels = {
      qr: "Pindai QR ini dengan WhatsApp.",
      connecting: "Menyambungkan ke WhatsApp...",
      connected: "WhatsApp terhubung.",
      disconnected: "Sesi terputus, mencoba menyambung ulang...",
      logged_out: "Sesi berakhir. Tampilkan QR baru untuk menghubungkan ulang.",
      error: "wa-bridge tidak bisa dihubungi.",
    };
    const status = h("p", { class: "muted", "aria-live": "polite" });
    const qr = h("img", { class: "qr", alt: "QR WhatsApp", hidden: true });
    const restart = h("button", { type: "button", class: "btn btn-quiet btn-small", hidden: true }, "Tampilkan QR baru");
    const box = h("div", { class: "connected" }, status, qr, restart,
      h("p", { class: "muted" }, "Buka WhatsApp di ponsel, masuk ke Perangkat tertaut, lalu pindai QR ini."),
      initial.hint ? h("p", { class: "muted" }, initial.hint) : null);
    let timer = null;
    let first = true;
    const apply = (data) => {
      const state = data?.status ?? "disconnected";
      const phone = state === "connected" && data?.phone ? ` (${data.phone})` : "";
      status.textContent = `${labels[state] ?? state}${phone}${data?.error ? ` ${data.error}` : ""}`;
      if (data?.qr) {
        qr.src = data.qr;
        qr.hidden = false;
      } else {
        qr.hidden = true;
        qr.removeAttribute("src");
      }
      restart.hidden = state !== "logged_out";
      if (state === "connected") timer?.stop();
    };
    apply(initial);
    restart.addEventListener("click", async () => {
      restart.disabled = true;
      try {
        apply(await api(`/clients/${detail.id}/channels/${res.id}/whatsapp/connect`, { method: "POST" }));
      } catch (err) {
        status.textContent = err.message;
      } finally {
        restart.disabled = false;
      }
    });
    timer = poll(async () => {
      if (!first && !box.isConnected) {
        timer.stop();
        return;
      }
      first = false;
      try {
        apply(await api(`/clients/${detail.id}/channels/${res.id}/whatsapp`));
      } catch (err) {
        status.textContent = err.message;
      }
    }, 2500);
    return box;
  }

  function copyRow(label, value) {
    return h("div", { class: "copy-row" }, h("span", { class: "field-label" }, label),
      h("input", { class: "input mono", readonly: true, value, "aria-label": label }), copyButton(value));
  }

  // ---------- tab pengetahuan ----------

  function knowledgeTab(panel) {
    const box = h("div");
    replace(panel, box);
    renderKnowledge(box);
  }

  async function renderKnowledge(box) {
    replace(box, loadingState());
    let docs;
    try {
      docs = await api(`/clients/${detail.id}/knowledge`);
    } catch (err) {
      replace(box, errorState(err, () => renderKnowledge(box)));
      return;
    }
    const file = h("input", { type: "file", id: "kfile", class: "sr-only", accept: ".pdf,.docx,.txt,.md,.csv,.json,.html" });
    file.addEventListener("change", async () => {
      if (!file.files[0]) return;
      const form = new FormData();
      form.append("file", file.files[0]);
      try {
        const res = await api(`/clients/${detail.id}/knowledge`, { method: "POST", form });
        toast(`Dokumen tersimpan: ${res.chunks} potongan${res.embedded ? "" : ", belum di-embed (pencarian memakai kata kunci)"}.`);
        await loadClients(true);
        renderKnowledge(box);
      } catch (err) { toast(err.message, "error"); }
    });
    const missing = docs.some((d) => !d.embedded);
    const queryInput = h("input", { class: "input", type: "search", placeholder: "Tanyakan sesuatu seperti pengguna bertanya", "aria-label": "Uji pencarian" });
    const results = h("div", { "aria-live": "polite" });
    const searchForm = h("form", { class: "search-form" }, queryInput, h("button", { type: "submit", class: "btn btn-quiet" }, "Uji pencarian"));
    searchForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!queryInput.value.trim()) return;
      replace(results, loadingState("Mencari"));
      try {
        const hits = await api(`/clients/${detail.id}/knowledge/search`, { method: "POST", json: { query: queryInput.value.trim() } });
        replace(results, hits.length
          ? h("ol", { class: "hits" }, hits.map((x) => h("li", {}, h("p", { class: "muted" }, `${x.title} · skor ${x.score}`), h("p", { class: "msg-text" }, x.content))))
          : emptyState("Tidak ada potongan yang cukup relevan.", "Bot tidak akan menyisipkan konteks untuk pertanyaan ini. Turunkan RAG_MIN_SCORE bila seharusnya ada, atau tambah dokumen."));
      } catch (err) { replace(results, errorState(err)); }
    });
    replace(box,
      h("div", { class: "toolbar" },
        h("label", { class: "btn btn-primary", for: "kfile", tabindex: "0", role: "button",
          onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); file.click(); } } }, "Unggah dokumen"),
        file,
        h("button", { type: "button", class: "btn btn-quiet", onclick: addTextDialog(box) }, "Tempel teks"),
        missing ? h("button", { type: "button", class: "btn btn-quiet", onclick: () => reindex(box) }, "Embed ulang semua") : null),
      docs.length
        ? table(["Dokumen", { label: "Potongan", num: true }, "Pencarian", "Ditambahkan", ""],
          docs.map((d) => h("tr", {},
            h("th", { scope: "row" }, d.title, d.filename && d.filename !== d.title ? h("span", { class: "muted" }, ` (${d.filename})`) : null),
            h("td", { class: "num" }, num(d.chunks)),
            h("td", {}, badge(d.embedded ? "Semantik" : "Kata kunci", d.embedded ? "ok" : "attn")),
            h("td", {}, fmtDateTime(d.created_at)),
            h("td", {}, h("div", { class: "row-actions" }, h("button", { type: "button", class: "btn btn-quiet btn-small", onclick: () => removeDoc(d, box) }, "Hapus"))))),
          "Bahan referensi")
        : emptyState("Belum ada bahan referensi.", "Unggah tulisan, transkrip, catatan, atau profil orangnya (PDF, DOCX, TXT, MD, CSV). Bot memakainya untuk fakta spesifik. Tanpa ini bot hanya menjawab dari gaya yang kamu isi dan pengetahuan umum model."),
      docs.length ? section("Uji apa yang akan ditemukan bot", searchForm, results) : null,
      missing ? h("p", { class: "muted" }, 'Dokumen berlabel "Kata kunci" belum di-embed, biasanya karena GEMINI_API_KEY kosong saat diunggah. Isi kunci lalu pilih "Embed ulang semua".') : null);
  }

  function addTextDialog(box) {
    return () => {
      const title = h("input", { class: "input", type: "text" });
      const text = h("textarea", { class: "textarea", rows: 12 });
      const error = h("p", { class: "form-error", role: "alert", hidden: true });
      openDialog({
        title: "Tempel teks pengetahuan", wide: true,
        body: [field("Judul", title), field("Isi", text), error],
        actions: [
          { label: "Batal", kind: "quiet" },
          {
            label: "Simpan dokumen", kind: "primary", keepOpen: true,
            onClick: async () => {
              if (!title.value.trim() || !text.value.trim()) { error.textContent = "Judul dan isi wajib diisi."; error.hidden = false; return false; }
              try {
                await api(`/clients/${detail.id}/knowledge/text`, { method: "POST", json: { title: title.value.trim(), text: text.value } });
                toast("Dokumen tersimpan.");
                document.querySelector("dialog")?.close();
                await loadClients(true);
                renderKnowledge(box);
                return false;
              } catch (err) { error.textContent = err.message; error.hidden = false; return false; }
            },
          },
        ],
      });
    };
  }

  async function removeDoc(d, box) {
    const ok = await confirmDialog({ title: "Hapus dokumen?", message: `"${d.title}" dihapus beserta ${d.chunks} potongannya. Bot tidak lagi memakainya.`, confirmLabel: "Hapus dokumen", danger: true });
    if (!ok) return;
    try {
      await api(`/clients/${detail.id}/knowledge/${d.id}`, { method: "DELETE" });
      toast("Dokumen dihapus.");
      await loadClients(true);
      renderKnowledge(box);
    } catch (err) { toast(err.message, "error"); }
  }

  async function reindex(box) {
    try {
      const res = await api(`/clients/${detail.id}/knowledge-reindex`, { method: "POST" });
      toast(`${res.chunks} potongan di-embed ulang.`);
      renderKnowledge(box);
    } catch (err) { toast(err.message, "error"); }
  }

  // ---------- tab data ----------

  function dataTab(panel) {
    const user = h("input", { class: "input mono", type: "text", placeholder: "telegram:123456789", autocomplete: "off" });
    replace(panel,
      section("Hapus data satu pengguna",
        h("p", { class: "muted" }, "Menghapus semua percakapan, pesan, dan catatan persetujuan pengguna ini untuk profil ini (hak penghapusan data). Format ID: kanal:id, mis. telegram:123456789 atau web:visitor-abc12345."),
        h("div", { class: "search-form" }, user,
          h("button", { type: "button", class: "btn btn-danger", onclick: async () => {
            const id = user.value.trim();
            if (!id.includes(":")) { toast("Format ID harus kanal:id.", "error"); user.focus(); return; }
            if (!await confirmDialog({ title: "Hapus data pengguna?", message: `Semua data ${id} untuk ${detail.company_name} dihapus permanen.`, confirmLabel: "Hapus data", danger: true })) return;
            try {
              const r = await api(`/clients/${detail.id}/end-users/${encodeURIComponent(id)}`, { method: "DELETE" });
              toast(`Terhapus: ${r.conversations} percakapan, ${r.consent_logs} catatan persetujuan.`);
              user.value = "";
              loadClients(true);
            } catch (err) { toast(err.message, "error"); }
          } }, "Hapus data pengguna"))),
      section("Hapus profil",
        h("p", { class: "muted" }, "Menghapus profil beserta persona, kanal, bahan referensi, percakapan, dan catatan persetujuan. Tidak bisa dibatalkan."),
        h("button", { type: "button", class: "btn btn-danger", onclick: async () => {
          if (!await confirmDialog({ title: "Hapus profil beserta seluruh datanya?", message: `${detail.company_name} dan semua data terkait dihapus permanen.`, confirmLabel: "Hapus profil", danger: true, requireText: detail.company_name })) return;
          try {
            await api(`/clients/${detail.id}`, { method: "DELETE" });
            toast("Profil dihapus.");
            selected = null; detail = null;
            history.replaceState(null, "", "#/klien");
            await loadClients();
          } catch (err) { toast(err.message, "error"); }
        } }, "Hapus profil")));
  }

  loadClients();
  return () => {};
}
