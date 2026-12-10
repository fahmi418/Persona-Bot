const fs = require("fs");
const path = require("path");
const express = require("express");
const QRCode = require("qrcode");
const pino = require("pino");
const {
  default: makeWASocket,
  useMultiFileAuthState,
  DisconnectReason,
  fetchLatestBaileysVersion,
  getContentType,
  downloadMediaMessage,
  Browsers,
} = require("@whiskeysockets/baileys");

const PORT = Number(process.env.PORT || 3001);
const SESSIONS_DIR = process.env.SESSIONS_DIR || path.join(__dirname, "sessions");
const ENGINE_BASE_URL = (process.env.ENGINE_BASE_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
const BRIDGE_TOKEN = process.env.BRIDGE_TOKEN || "";
const MAX_MEDIA_BYTES = Number(process.env.MAX_MEDIA_MB || 10) * 1024 * 1024;
const MEDIA_TTL_MS = Number(process.env.MEDIA_TTL_MINUTES || 15) * 60_000;
const RECONNECT_MIN_MS = 2_000;
const RECONNECT_MAX_MS = 30_000;

const logger = pino({ level: process.env.LOG_LEVEL || "warn" });
const sessions = new Map();
const media = new Map();

function session(accountId) {
  if (!sessions.has(accountId)) {
    sessions.set(accountId, {
      id: accountId,
      sock: null,
      status: "disconnected",
      qr: null,
      phone: null,
      name: null,
      webhookUrl: null,
      webhookSecret: "",
      reconnectMs: RECONNECT_MIN_MS,
      reconnectTimer: null,
      manualClose: false,
    });
  }
  return sessions.get(accountId);
}

function statusPayload(s) {
  return {
    session_id: s.id,
    status: s.status,
    qr: s.qr,
    phone: s.phone,
    name: s.name,
  };
}

function metaPath(accountId) {
  return path.join(SESSIONS_DIR, accountId, "session.json");
}

function saveMeta(s) {
  fs.mkdirSync(path.dirname(metaPath(s.id)), { recursive: true });
  fs.writeFileSync(
    metaPath(s.id),
    JSON.stringify({ webhook_url: s.webhookUrl, webhook_secret: s.webhookSecret })
  );
}

function loadMeta(accountId) {
  try {
    return JSON.parse(fs.readFileSync(metaPath(accountId), "utf8"));
  } catch {
    return null;
  }
}

function bareJid(jid) {
  const [user, domain] = String(jid).split("@");
  if (!domain) return jid;
  return `${user.split(":")[0]}@${domain}`;
}

function toJid(to) {
  const value = String(to || "").trim();
  if (value.includes("@")) return bareJid(value);
  return `${value.replace(/\D/g, "")}@s.whatsapp.net`;
}

function unwrapMessage(message) {
  let current = message || {};
  for (let i = 0; i < 4; i += 1) {
    const type = getContentType(current);
    if (!type) return [null, null];
    const content = current[type];
    const wrapper =
      type === "ephemeralMessage" ||
      type === "viewOnceMessage" ||
      type === "viewOnceMessageV2" ||
      type === "viewOnceMessageV2Extension" ||
      type === "documentWithCaptionMessage";
    if (wrapper && content && content.message) {
      current = content.message;
      continue;
    }
    return [type, content];
  }
  return [null, null];
}

async function storeMedia(s, msg, type, content) {
  const declared = Number(content && content.fileLength ? content.fileLength : 0);
  if (declared > MAX_MEDIA_BYTES) return null;
  let buffer;
  try {
    buffer = await downloadMediaMessage(
      msg,
      "buffer",
      {},
      { logger, reuploadRequest: s.sock.updateMediaMessage }
    );
  } catch (err) {
    console.error(`[${s.id}] unduh media gagal:`, err.message);
    return null;
  }
  if (!buffer || buffer.length > MAX_MEDIA_BYTES) return null;
  const id = `${msg.key.id}:${Date.now().toString(36)}`;
  const mime = content?.mimetype || (type === "imageMessage" ? "image/jpeg" : "application/octet-stream");
  const filename = content?.fileName || "";
  media.set(id, { buffer, mime, filename, expires: Date.now() + MEDIA_TTL_MS });
  return { id, kind: type === "imageMessage" ? "image" : "document", mime, filename };
}

async function postWebhook(s, payload) {
  if (!s.webhookUrl) return;
  let lastError = null;
  for (let attempt = 1; attempt <= 2; attempt += 1) {
    try {
      const res = await fetch(s.webhookUrl, {
        method: "POST",
        headers: { "content-type": "application/json", "x-bridge-secret": s.webhookSecret },
        body: JSON.stringify(payload),
      });
      if (res.ok) return;
      lastError = new Error(`webhook HTTP ${res.status}`);
    } catch (err) {
      lastError = err;
    }
    if (attempt === 1) await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
  console.error(`[${s.id}] kirim webhook gagal:`, lastError?.message || "tidak diketahui");
}

async function handleMessage(s, msg) {
  const key = msg.key || {};
  const remote = key.remoteJid;
  if (!remote || key.fromMe) return;
  if (remote === "status@broadcast" || remote.endsWith("@g.us") || remote.endsWith("@broadcast") || remote.endsWith("@newsletter")) {
    return;
  }
  const [type, content] = unwrapMessage(msg.message);
  if (!type) return;

  let text = "";
  let mediaRef = null;
  if (type === "conversation") {
    text = content || "";
  } else if (type === "extendedTextMessage") {
    text = content?.text || "";
  } else if (type === "imageMessage" || type === "documentMessage") {
    text = content?.caption || "";
    mediaRef = await storeMedia(s, msg, type, content);
  } else {
    return;
  }
  if (!text && !mediaRef) return;

  await postWebhook(s, {
    messages: [
      {
        id: key.id,
        from: bareJid(remote),
        push_name: msg.pushName || "",
        text,
        media: mediaRef ? [mediaRef] : [],
      },
    ],
  });
}

async function startSession(s) {
  if (s.sock && (s.status === "connected" || s.status === "connecting" || s.status === "qr")) return;
  clearTimeout(s.reconnectTimer);
  s.manualClose = false;
  s.status = "connecting";
  s.qr = null;

  const dir = path.join(SESSIONS_DIR, s.id);
  fs.mkdirSync(dir, { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(dir);
  const { version } = await fetchLatestBaileysVersion();
  const sock = makeWASocket({
    version,
    auth: state,
    logger,
    printQRInTerminal: false,
    browser: Browsers.ubuntu("Chrome"),
    markOnlineOnConnect: false,
    syncFullHistory: false,
    generateHighQualityLinkPreview: false,
    getMessage: async () => undefined,
  });
  s.sock = sock;

  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      s.status = "qr";
      QRCode.toDataURL(qr, { margin: 1, width: 320 })
        .then((dataUrl) => {
          s.qr = dataUrl;
        })
        .catch((err) => console.error(`[${s.id}] buat QR gagal:`, err.message));
    }
    if (connection === "open") {
      s.status = "connected";
      s.qr = null;
      s.reconnectMs = RECONNECT_MIN_MS;
      s.phone = sock.user?.id ? bareJid(sock.user.id).split("@")[0] : null;
      s.name = sock.user?.name || null;
      console.log(`[${s.id}] terhubung sebagai ${s.phone || "tidak diketahui"}`);
    }
    if (connection === "close") {
      const code = lastDisconnect?.error?.output?.statusCode;
      s.sock = null;
      if (code === DisconnectReason.loggedOut) {
        s.status = "logged_out";
        s.qr = null;
        fs.rmSync(dir, { recursive: true, force: true });
        return;
      }
      if (s.manualClose) return;
      s.status = "disconnected";
      s.reconnectTimer = setTimeout(() => {
        startSession(s).catch((err) => {
          console.error(`[${s.id}] sambung ulang gagal:`, err.message);
          s.status = "disconnected";
        });
      }, s.reconnectMs);
      s.reconnectMs = Math.min(s.reconnectMs * 2, RECONNECT_MAX_MS);
    }
  });
  sock.ev.on("messages.upsert", (event) => {
    if (event.type !== "notify") return;
    for (const msg of event.messages) {
      handleMessage(s, msg).catch((err) => console.error(`[${s.id}] gagal memproses pesan:`, err.message));
    }
  });
}

const app = express();
app.use(express.json({ limit: "1mb" }));

app.get("/healthz", (_req, res) => {
  res.json({ ok: true, sessions: sessions.size });
});

app.use((req, res, next) => {
  if (!BRIDGE_TOKEN) return next();
  const token = String(req.headers.authorization || "").replace(/^Bearer\s+/i, "");
  if (token !== BRIDGE_TOKEN) return res.status(401).json({ error: "token bridge tidak valid" });
  next();
});

const route = (fn) => (req, res) => {
  Promise.resolve(fn(req, res)).catch((err) => {
    console.error(err);
    if (!res.headersSent) res.status(500).json({ error: err.message });
  });
};

function requireSession(req, res, next) {
  if (!/^[A-Za-z0-9_-]{1,80}$/.test(req.params.id)) {
    return res.status(400).json({ error: "id sesi tidak valid" });
  }
  next();
}

app.get("/sessions", (_req, res) => {
  res.json({ sessions: [...sessions.values()].map(statusPayload) });
});

app.post(
  "/sessions/:id/connect",
  requireSession,
  route(async (req, res) => {
    const s = session(req.params.id);
    const webhookUrl = req.body?.webhook_url || (req.body?.webhook_path ? `${ENGINE_BASE_URL}${req.body.webhook_path}` : null);
    if (webhookUrl) s.webhookUrl = webhookUrl;
    if (req.body?.webhook_secret) s.webhookSecret = req.body.webhook_secret;
    if (s.webhookUrl) saveMeta(s);
    if (s.sock && (s.status === "connected" || s.status === "connecting" || s.status === "qr")) {
      return res.json(statusPayload(s));
    }
    await startSession(s);
    res.json(statusPayload(s));
  })
);

app.get(
  "/sessions/:id/status",
  requireSession,
  route(async (req, res) => {
    res.json(statusPayload(session(req.params.id)));
  })
);

app.post(
  "/sessions/:id/send",
  requireSession,
  route(async (req, res) => {
    const s = session(req.params.id);
    if (!s.sock || s.status !== "connected") {
      return res.status(409).json({ error: "WhatsApp belum terhubung" });
    }
    const to = toJid(req.body?.to);
    const text = String(req.body?.text || "");
    if (!text) return res.status(422).json({ error: "teks kosong" });
    await s.sock.sendMessage(to, { text });
    s.sock.sendPresenceUpdate("paused", to).catch(() => {});
    res.json({ ok: true });
  })
);

app.post(
  "/sessions/:id/typing",
  requireSession,
  route(async (req, res) => {
    const s = session(req.params.id);
    if (s.sock && s.status === "connected") {
      await s.sock.sendPresenceUpdate("composing", toJid(req.body?.to)).catch(() => {});
    }
    res.json({ ok: true });
  })
);

app.post(
  "/sessions/:id/logout",
  requireSession,
  route(async (req, res) => {
    const s = session(req.params.id);
    s.manualClose = true;
    clearTimeout(s.reconnectTimer);
    try {
      await s.sock?.logout();
    } catch {
      s.sock = null;
    }
    s.sock = null;
    s.status = "logged_out";
    s.qr = null;
    fs.rmSync(path.join(SESSIONS_DIR, s.id), { recursive: true, force: true });
    res.json(statusPayload(s));
  })
);

app.get(
  "/sessions/:id/media/:mediaId",
  requireSession,
  route(async (req, res) => {
    const item = media.get(req.params.mediaId);
    if (!item || item.expires < Date.now()) {
      media.delete(req.params.mediaId);
      return res.status(404).json({ error: "media tidak ditemukan atau kedaluwarsa" });
    }
    res.type(item.mime || "application/octet-stream").send(item.buffer);
  })
);

setInterval(() => {
  const now = Date.now();
  for (const [id, item] of media) {
    if (item.expires < now) media.delete(id);
  }
}, 60_000).unref();

function restoreSessions() {
  if (!fs.existsSync(SESSIONS_DIR)) return;
  for (const name of fs.readdirSync(SESSIONS_DIR)) {
    const meta = loadMeta(name);
    if (!meta || !meta.webhook_url) continue;
    const s = session(name);
    s.webhookUrl = meta.webhook_url;
    s.webhookSecret = meta.webhook_secret || "";
    startSession(s).catch((err) => console.error(`[${name}] pulihkan sesi gagal:`, err.message));
  }
}

const server = app.listen(PORT, () => {
  console.log(`wa-bridge mendengarkan di port ${PORT}`);
  restoreSessions();
});

function shutdown() {
  server.close(() => process.exit(0));
  for (const s of sessions.values()) {
    clearTimeout(s.reconnectTimer);
    s.manualClose = true;
    s.sock?.end?.(undefined);
  }
  setTimeout(() => process.exit(0), 3_000).unref();
}

process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
