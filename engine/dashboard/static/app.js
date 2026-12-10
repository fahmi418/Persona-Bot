import { h, replace } from "./js/dom.js";
import { api, ApiError, getKey, setKey, setUnauthorizedHandler } from "./js/api.js";
import { poll } from "./js/ui.js";

const ROUTES = {
  pantau: { label: "Pantau", load: () => import("./js/views/pantau.js") },
  persona: { label: "Persona", load: () => import("./js/views/persona.js") },
  percakapan: { label: "Percakapan", load: () => import("./js/views/percakapan.js") },
  klien: { label: "Profil", load: () => import("./js/views/klien.js") },
  sistem: { label: "Sistem", load: () => import("./js/views/sistem.js") },
};
const BASE_TITLE = "Konsol Persona AI";

const app = document.getElementById("app");
let cleanup = null;
let queuePoll = null;

// ---------- tema ----------

function currentTheme() {
  const saved = (() => { try { return localStorage.getItem("persona-theme"); } catch { return null; } })();
  return saved || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
}
applyTheme(currentTheme());

// ---------- masuk ----------

function renderLogin(message = "") {
  stopEverything();
  document.title = `Masuk | ${BASE_TITLE}`;
  const input = h("input", { class: "input", id: "key", type: "password", autocomplete: "current-password", required: true });
  const error = h("p", { class: "form-error", role: "alert", hidden: !message }, message);
  const submit = h("button", { class: "btn btn-primary", type: "submit" }, "Masuk");
  const form = h("form", { class: "login-card", novalidate: true },
    h("h1", {}, BASE_TITLE),
    h("p", { class: "muted" }, "Masukkan ADMIN_API_KEY dari file .env server. Kunci hanya disimpan selama tab ini terbuka."),
    h("label", { class: "field", for: "key" }, h("span", { class: "field-label" }, "Kunci admin"), input),
    error,
    submit);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!input.value.trim()) { error.hidden = false; error.textContent = "Kunci admin belum diisi."; input.focus(); return; }
    submit.disabled = true;
    setKey(input.value.trim());
    try {
      await api("/system/status", { quiet401: true });
      start();
    } catch (err) {
      error.hidden = false;
      error.textContent = err instanceof ApiError && err.status === 401
        ? "Kunci admin salah."
        : err.message;
      input.focus();
    } finally {
      submit.disabled = false;
    }
  });
  replace(app, h("main", { class: "login", id: "main" }, form));
  input.focus();
}

setUnauthorizedHandler(() => renderLogin("Sesi berakhir atau kunci admin salah. Masuk lagi."));

// ---------- kerangka ----------

function stopEverything() {
  cleanup?.();
  cleanup = null;
  queuePoll?.stop();
  queuePoll = null;
}

function parseHash() {
  const [name, ...params] = (location.hash.replace(/^#\/?/, "") || "pantau").split("/");
  return { name: ROUTES[name] ? name : "pantau", params };
}

function start() {
  stopEverything();
  const links = Object.entries(ROUTES).map(([name, route]) =>
    h("a", { class: "nav-link", href: `#/${name}`, dataset: { route: name } }, route.label,
      name === "percakapan" ? h("span", { class: "nav-count", id: "queue-count", hidden: true }) : null));
  const themeButton = h("button", { type: "button", class: "btn btn-quiet", onclick: toggleTheme }, themeLabel());
  function themeLabel() { return document.documentElement.dataset.theme === "dark" ? "Tema terang" : "Tema gelap"; }
  function toggleTheme() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem("persona-theme", next); } catch { /* abaikan */ }
    themeButton.textContent = themeLabel();
  }
  const main = h("main", { id: "main", tabindex: "-1", class: "main" });
  replace(app, h("div", { class: "shell" },
    h("aside", { class: "rail" },
      h("p", { class: "brand" }, BASE_TITLE),
      h("nav", { "aria-label": "Menu utama", class: "nav" }, links),
      h("div", { class: "rail-foot" },
        themeButton,
        h("button", { type: "button", class: "btn btn-quiet", onclick: () => { setKey(""); renderLogin(); } }, "Keluar"))),
    main));

  queuePoll = poll(async () => {
    try {
      const rows = await api("/conversations", { params: { status: "escalated", limit: 200 } });
      const waiting = rows.filter((c) => c.awaiting_human).length;
      const badge = document.getElementById("queue-count");
      if (badge) {
        badge.hidden = waiting === 0;
        badge.textContent = waiting;
        badge.setAttribute("aria-label", `${waiting} percakapan menunggu balasanmu`);
      }
      document.title = waiting ? `(${waiting}) ${BASE_TITLE}` : BASE_TITLE;
    } catch { /* indikator utama ada di tiap halaman */ }
  }, 8000);

  route();
}

async function route() {
  const main = document.getElementById("main");
  if (!main || !getKey()) return;
  const { name, params } = parseHash();
  cleanup?.();
  cleanup = null;
  for (const link of document.querySelectorAll(".nav-link")) {
    link.toggleAttribute("aria-current", link.dataset.route === name);
    if (link.dataset.route === name) link.setAttribute("aria-current", "page");
  }
  replace(main, h("p", { class: "state state-loading", role: "status" }, "Memuat halaman"));
  try {
    const view = await ROUTES[name].load();
    replace(main);
    cleanup = view.mount(main, { params, navigate: (path) => { location.hash = `#/${path}`; } }) ?? null;
    if (!params.length) main.focus({ preventScroll: true });
  } catch (err) {
    replace(main, h("div", { class: "state state-error", role: "alert" },
      h("p", { class: "state-title" }, "Halaman gagal dimuat"), h("p", { class: "state-hint" }, err.message)));
  }
}

window.addEventListener("hashchange", route);

if (getKey()) {
  api("/system/status").then(start).catch((err) => {
    if (!(err instanceof ApiError && err.status === 401)) renderLogin(err.message);
  });
} else {
  renderLogin();
}
