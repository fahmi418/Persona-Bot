import { h, replace } from "../dom.js";
import { api } from "../api.js";
import { badge, emptyState, errorState, field, loadingState, toast } from "../ui.js";

/** Pintu masuk ke form persona: satu profil langsung dibuka, kosong membuat profil baru, banyak memilih dulu. */
export function mount(root) {
  const body = h("div");
  replace(root, h("header", { class: "page-head" }, h("h1", {}, "Persona")), body);
  const open = (id) => location.replace(`${location.pathname}#/klien/${id}/gaya`);
  let alive = true;

  async function load() {
    replace(body, loadingState());
    try {
      const profiles = await api("/clients");
      if (!alive) return;
      if (profiles.length === 1) return open(profiles[0].id);
      replace(body, profiles.length ? chooser(profiles) : createForm());
    } catch (err) {
      replace(body, errorState(err, load));
    }
  }

  function chooser(profiles) {
    return h("div", {},
      h("p", { class: "muted" }, "Pilih profil yang gaya bicaranya ingin kamu atur."),
      h("ul", { class: "pick-list" }, profiles.map((c) => h("li", {},
        h("a", { class: "pick-row", href: `#/klien/${c.id}/gaya` },
          h("strong", {}, c.company_name),
          h("span", { class: "muted" }, c.persona_name ? `Asisten ${c.persona_name}` : "Belum ada persona"),
          c.persona_name ? null : badge("Belum diisi", "attn"))))));
  }

  function createForm() {
    const name = h("input", { class: "input", type: "text", autocomplete: "off", maxlength: 100 });
    const error = h("p", { class: "form-error", role: "alert", hidden: true });
    const submit = h("button", { type: "submit", class: "btn btn-primary" }, "Lanjut isi gaya bicara");
    const form = h("form", { class: "form narrow", novalidate: true },
      emptyState("Belum ada persona.", "Tulis nama orang yang gaya bicaranya ingin ditiru, lalu isi profil, nada, dan contoh obrolannya."),
      field("Nama orang yang ditiru", name, "Boleh namamu sendiri atau orang lain. Bot selalu mengaku sebagai AI bila ditanya, dan pesan persetujuan menyebut bahwa ini AI yang meniru gaya orang itu."),
      error, submit);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      error.hidden = true;
      if (!name.value.trim()) {
        error.textContent = "Nama orang yang ditiru wajib diisi.";
        error.hidden = false;
        name.focus();
        return;
      }
      submit.disabled = true;
      try {
        const res = await api("/clients", { method: "POST", json: { company_name: name.value.trim() } });
        toast("Profil dibuat. Lanjut isi gaya bicara.");
        open(res.client_id);
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
        submit.disabled = false;
      }
    });
    return form;
  }

  load();
  return () => { alive = false; };
}
