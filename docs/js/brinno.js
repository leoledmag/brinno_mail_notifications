// Brinno DUO client for the browser.
//
// Written from scratch from what the official Android app does (analysed for
// interoperability); no code from the app is included. Works in browsers and
// in Node >= 22 (global fetch and WebSocket).

export const FIREBASE = {
  apiKey: "AIzaSyAZtuEVFCjCkTFKPN98Jrc8r1zNJTxoSXA",
  databaseURL: "https://brinnophv.firebaseio.com",
};

const AUTH_URL = "https://identitytoolkit.googleapis.com/v1/accounts";
const TOKEN_URL = "https://securetoken.googleapis.com/v1/token";

export class BrinnoError extends Error {
  constructor(message, code) {
    super(message);
    this.code = code;
  }
}

// ---------------------------------------------------------------------------
// Firebase Auth + Realtime Database (REST)
// ---------------------------------------------------------------------------

export class BrinnoCloud {
  constructor(storage = null) {
    this.storage = storage; // something with getItem/setItem/removeItem, or null
    this.idToken = null;
    this.expiresAt = 0;
    this.refreshToken = null;
    this.uid = null;
    this.email = null;
    if (storage) {
      try {
        const saved = JSON.parse(storage.getItem("brinnoduo.session") || "null");
        if (saved && saved.refreshToken) {
          this.refreshToken = saved.refreshToken;
          this.uid = saved.uid;
          this.email = saved.email;
        }
      } catch {
        /* ignore */
      }
    }
  }

  get loggedIn() {
    return Boolean(this.refreshToken && this.uid);
  }

  _save() {
    if (!this.storage) return;
    try {
      if (this.refreshToken) {
        this.storage.setItem(
          "brinnoduo.session",
          JSON.stringify({ refreshToken: this.refreshToken, uid: this.uid, email: this.email }),
        );
      } else {
        this.storage.removeItem("brinnoduo.session");
      }
    } catch {
      /* storage unavailable */
    }
  }

  async _post(url, body, form = false) {
    let res;
    try {
      res = await fetch(`${url}?key=${FIREBASE.apiKey}`, {
        method: "POST",
        headers: { "Content-Type": form ? "application/x-www-form-urlencoded" : "application/json" },
        body: form ? new URLSearchParams(body).toString() : JSON.stringify(body),
      });
    } catch (err) {
      throw new BrinnoError(`No se puede conectar con Firebase: ${err.message}`, "network");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const code = (data.error && (data.error.message || data.error)) || `HTTP ${res.status}`;
      throw new BrinnoError(authMessage(String(code)), String(code));
    }
    return data;
  }

  _setTokens(idToken, refreshToken, uid, expiresIn, email) {
    this.idToken = idToken;
    this.refreshToken = refreshToken || this.refreshToken;
    this.uid = uid || this.uid;
    if (email) this.email = email;
    this.expiresAt = Date.now() + (Number(expiresIn) || 3600) * 1000 - 300000;
    this._save();
  }

  async login(email, password) {
    const d = await this._post(`${AUTH_URL}:signInWithPassword`, { email, password, returnSecureToken: true });
    this._setTokens(d.idToken, d.refreshToken, d.localId, d.expiresIn, d.email || email);
    return this.uid;
  }

  async register(email, password) {
    const d = await this._post(`${AUTH_URL}:signUp`, { email, password, returnSecureToken: true });
    this._setTokens(d.idToken, d.refreshToken, d.localId, d.expiresIn, d.email || email);
    // Same as the app: create the profile with the e-mail.
    await this.patch(`/userProfile/${this.uid}`, { email });
    return this.uid;
  }

  async resetPassword(email) {
    await this._post(`${AUTH_URL}:sendOobCode`, { requestType: "PASSWORD_RESET", email });
  }

  logout() {
    this.idToken = null;
    this.refreshToken = null;
    this.uid = null;
    this.email = null;
    this._save();
  }

  async token() {
    if (this.idToken && Date.now() < this.expiresAt) return this.idToken;
    if (!this.refreshToken) throw new BrinnoError("Sesión no iniciada", "not_logged_in");
    try {
      const d = await this._post(TOKEN_URL, { grant_type: "refresh_token", refresh_token: this.refreshToken }, true);
      this._setTokens(d.id_token, d.refresh_token, d.user_id, d.expires_in);
    } catch (err) {
      if (err.code !== "network") this.logout();
      throw err;
    }
    return this.idToken;
  }

  async _db(method, path, { body, query = {} } = {}) {
    const auth = await this.token();
    const params = new URLSearchParams({ ...query, auth });
    let res;
    try {
      res = await fetch(`${FIREBASE.databaseURL}${path}.json?${params}`, {
        method,
        headers: body === undefined ? {} : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (err) {
      throw new BrinnoError(`No se puede conectar con la base de datos: ${err.message}`, "network");
    }
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      const msg = (data && data.error) || `HTTP ${res.status}`;
      throw new BrinnoError(String(msg), res.status === 401 || res.status === 403 ? "PERMISSION_DENIED" : String(res.status));
    }
    return data;
  }

  get(path, query) {
    return this._db("GET", path, { query });
  }

  patch(path, body) {
    return this._db("PATCH", path, { body });
  }

  remove(path) {
    return this._db("DELETE", path);
  }

  async cameras() {
    let data;
    try {
      data = await this.get("/cameras", { orderBy: '"userUID"', equalTo: JSON.stringify(this.uid) });
    } catch (err) {
      if (!/index/i.test(err.message)) throw err;
      const all = (await this.get("/cameras")) || {};
      data = Object.fromEntries(
        Object.entries(all).filter(([, c]) => c && (c.userUID === this.uid || c.UserUID === this.uid)),
      );
    }
    return Object.values(data || {})
      .filter((c) => c && typeof c === "object")
      .map(normalizeCamera)
      .sort((a, b) => a.name.localeCompare(b.name));
  }

  async profile() {
    return (await this.get(`/userProfile/${this.uid}`)) || {};
  }

  async saveProfile(changes) {
    const now = new Date().toUTCString();
    return this.patch(`/userProfile/${this.uid}`, { ...changes, dateModified: now });
  }

  async addCamera(mac, name) {
    const id = mac.toUpperCase();
    if (!/^[0-9A-F]{12}$/.test(id)) throw new BrinnoError("La MAC debe tener 12 caracteres 0-9 / A-F", "bad_mac");
    const record = {
      MAC: id,
      cameraID: id,
      cameraName: name || id,
      userUID: this.uid,
      batteryPercent: "?",
      firmwareRevision: "?",
      dateOfLastContact: "",
      isConnected: false,
    };
    try {
      await this.patch(`/cameras/${id}`, record);
    } catch (err) {
      if (err.code === "PERMISSION_DENIED") {
        throw new BrinnoError(`La cámara ${id} ya está registrada en otra cuenta`, "duplicate");
      }
      throw err;
    }
  }

  renameCamera(id, name) {
    return this.patch(`/cameras/${id}`, { cameraName: name });
  }

  removeCamera(id) {
    return this.remove(`/cameras/${id}`);
  }
}

function authMessage(code) {
  const map = {
    EMAIL_NOT_FOUND: "No existe ninguna cuenta con ese correo",
    INVALID_PASSWORD: "Contraseña incorrecta",
    INVALID_LOGIN_CREDENTIALS: "Correo o contraseña incorrectos",
    INVALID_EMAIL: "El correo no es válido",
    USER_DISABLED: "La cuenta está desactivada",
    EMAIL_EXISTS: "Ya existe una cuenta con ese correo",
    TOO_MANY_ATTEMPTS_TRY_LATER: "Demasiados intentos; prueba más tarde",
    WEAK_PASSWORD: "La contraseña es demasiado débil (mínimo 6 caracteres)",
    API_KEY_HTTP_REFERRER_BLOCKED: "Brinno no permite iniciar sesión desde este sitio web",
  };
  const key = Object.keys(map).find((k) => code.startsWith(k));
  return key ? map[key] : code;
}

export function normalizeCamera(c) {
  const id = String(c.cameraID || c.MAC || "").toUpperCase();
  const battery = /\d+/.exec(String(c.batteryPercent ?? ""));
  return {
    id,
    name: String(c.cameraName || id),
    battery: battery ? Math.min(100, Number(battery[0])) : null,
    firmware: c.firmwareRevision && c.firmwareRevision !== "?" ? String(c.firmwareRevision) : null,
    lastContact: c.dateOfLastContact || null,
    connected: c.isConnected === true || c.isConnected === "Y" || c.isConnected === "true",
    csHostname: c.CSHostname || null,
    raw: c,
  };
}

// ---------------------------------------------------------------------------
// Camera server (live view, pictures, SD card) over WebSocket
// ---------------------------------------------------------------------------

export const CMD = {
  HELLO: 1,
  START_LIVE: 2,
  STOP_LIVE: 3,
  DIR_LIST: 4,
  GET_FILE: 5,
  TAKE_PICTURES: 6,
  DEVICE_STATUS: 7,
  REBOOT: 31,
};

export const DEFAULT_CAMSERVER_URL = "wss://phv-wss000.brinno.com:12318";
const PHV_SERVER_HOSTNAME = "10178.cs.my.brinno.com";

export function cameraServerUrl(csHostname) {
  if (csHostname && csHostname.length > 14) {
    const tail = csHostname.slice(-14).toUpperCase();
    const host = tail === ".RUMBLEDEV.COM" || tail === ".MY.BRINNO.COM" ? csHostname : PHV_SERVER_HOSTNAME;
    return `ws://${host}:12317`;
  }
  return DEFAULT_CAMSERVER_URL;
}

function newUid(cmd) {
  // (Date.now() << 5) | cmd, as 32-bit unsigned
  return ((((Date.now() >>> 0) << 5) | cmd) >>> 0);
}

function field(bytes, offset, size, text) {
  for (let i = 0; i < size; i++) bytes[offset + i] = 0;
  const n = Math.min(text.length, size - 1);
  for (let i = 0; i < n; i++) bytes[offset + i] = text.charCodeAt(i) & 0xff;
}

export class CamServer {
  constructor({ cameraId, email, csHostname = null, url = null, timeoutMs = 30000 }) {
    this.cameraId = String(cameraId).toUpperCase();
    this.email = email || "";
    this.url = url || cameraServerUrl(csHostname);
    this.timeoutMs = timeoutMs;
    this.ws = null;
    this.pending = null; // { uid, onData, resolve, reject, timer, stream }
    this.bytesRx = 0;
  }

  get open() {
    return this.ws && this.ws.readyState === 1;
  }

  connect() {
    if (typeof location !== "undefined" && location.protocol === "https:" && this.url.startsWith("ws://")) {
      return Promise.reject(
        new BrinnoError(
          `Tu cámara usa el servidor ${this.url} (sin cifrar) y el navegador no permite conectar a él desde una página https.`,
          "mixed_content",
        ),
      );
    }
    return new Promise((resolve, reject) => {
      let settled = false;
      const ws = new WebSocket(this.url);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      const fail = (msg) => {
        if (!settled) {
          settled = true;
          reject(new BrinnoError(msg, "connect"));
        }
      };
      const timer = setTimeout(() => fail("Tiempo agotado conectando con el servidor de Brinno"), 15000);
      ws.onopen = async () => {
        clearTimeout(timer);
        try {
          const msg = new Uint8Array(4 + 33 + 40);
          field(msg, 4, 33, this.cameraId);
          field(msg, 37, 40, this.email);
          await this._command(CMD.HELLO, msg, { timeoutMs: 15000 });
          settled = true;
          resolve();
        } catch (err) {
          settled = true;
          this.close();
          reject(err);
        }
      };
      ws.onerror = () => fail(`No se puede conectar con ${this.url}`);
      ws.onclose = () => {
        clearTimeout(timer);
        fail("El servidor cerró la conexión");
        this._fail(new BrinnoError("Conexión cerrada", "closed"));
        this.ws = null;
      };
      ws.onmessage = (ev) => this._onMessage(ev.data);
    });
  }

  close() {
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    }
    this._fail(new BrinnoError("Conexión cerrada", "closed"));
  }

  _fail(err) {
    const p = this.pending;
    this.pending = null;
    if (p) {
      clearTimeout(p.timer);
      p.reject(err);
    }
  }

  _arm(p) {
    clearTimeout(p.timer);
    p.timer = setTimeout(() => {
      if (this.pending === p) {
        this.pending = null;
        p.reject(new BrinnoError("Tiempo agotado: la cámara no responde", "timeout"));
      }
    }, p.timeoutMs);
  }

  _onMessage(data) {
    if (!(data instanceof ArrayBuffer) || data.byteLength < 8) return;
    this.bytesRx += data.byteLength;
    const dv = new DataView(data);
    const uid = dv.getUint32(data.byteLength - 4, true);
    const status = dv.getUint32(data.byteLength - 8, true);
    const p = this.pending;
    if (!p || uid !== p.uid) return;
    if (status !== 0) {
      this.pending = null;
      clearTimeout(p.timer);
      p.reject(new BrinnoError(`Error ${status}: la cámara puede estar dormida o desconectada`, "offline"));
      return;
    }
    const payload = new Uint8Array(data, 0, data.byteLength - 8);
    if (payload.length && p.onData) {
      this._arm(p);
      p.onData(payload);
      return;
    }
    this.pending = null;
    clearTimeout(p.timer);
    p.resolve(payload);
  }

  _command(cmd, msg, { onData = null, timeoutMs = this.timeoutMs } = {}) {
    if (!this.open) return Promise.reject(new BrinnoError("No conectado", "not_connected"));
    if (this.pending) this._cancelPending();
    const uid = newUid(cmd);
    new DataView(msg.buffer).setUint32(0, uid, true);
    return new Promise((resolve, reject) => {
      const p = { uid, onData, resolve, reject, timeoutMs, timer: null };
      this.pending = p;
      this._arm(p);
      this.ws.send(msg.buffer);
    });
  }

  _cancelPending() {
    const p = this.pending;
    this.pending = null;
    if (!p) return;
    clearTimeout(p.timer);
    if (p.onData && this.open) {
      const stop = new Uint8Array(4);
      new DataView(stop.buffer).setUint32(0, (((0xffffffff << 5) | CMD.STOP_LIVE) >>> 0), true);
      this.ws.send(stop.buffer);
    }
    p.resolve(new Uint8Array(0));
  }

  /** Start the live view; onFrame(Uint8Array jpeg). Resolves when it ends. */
  live(onFrame) {
    return this._command(CMD.START_LIVE, new Uint8Array(4), { onData: onFrame, timeoutMs: 30000 });
  }

  stopLive() {
    this._cancelPending();
  }

  takePictures() {
    return this._command(CMD.TAKE_PICTURES, new Uint8Array(8), { timeoutMs: 30000 });
  }

  async dirList() {
    const msg = new Uint8Array(5 + 129);
    msg[4] = 1;
    field(msg, 5, 129, "/");
    const payload = await this._command(CMD.DIR_LIST, msg, { timeoutMs: 30000 });
    const text = new TextDecoder().decode(payload).replace(/[\0\s]+$/, "");
    const data = text ? JSON.parse(text) : {};
    const days = (data.dirListV2 && data.dirListV2.days) || [];
    days.sort((a, b) => (a.dname < b.dname ? 1 : a.dname > b.dname ? -1 : 0));
    for (const day of days) {
      (day.events || []).sort((a, b) => (a.fname < b.fname ? 1 : a.fname > b.fname ? -1 : 0));
    }
    return days;
  }

  async captureSequence(dname, fname) {
    const msg = new Uint8Array(16);
    const dv = new DataView(msg.buffer);
    dv.setUint32(4, Number(dname) >>> 0, true);
    dv.setUint32(8, ((Number(fname) << 5) >>> 0), true);
    dv.setUint32(12, 255, true);
    const frames = [];
    await this._command(CMD.GET_FILE, msg, { onData: (f) => frames.push(f.slice()), timeoutMs: 60000 });
    return frames;
  }
}

// ---------------------------------------------------------------------------
// Wi-Fi password transmission by colour flashes
// ---------------------------------------------------------------------------

export const FLASH_BIT_MS = 150;
export const FLASH_LAST_BIT_MS = 450;
export const FLASH_COLORS = { black: "#000000", blue: "#0000ff", red: "#ff0000" };

/** CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF). */
export function crc16(text) {
  let crc = 0xffff;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    if (c > 255) continue;
    crc ^= c << 8;
    for (let b = 0; b < 8; b++) crc = crc & 0x8000 ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff;
  }
  return crc;
}

/**
 * The sequence of colours that sends a Wi-Fi password to the camera.
 * Returns [{ color, ms }]. Each bit: 1 = blue, 0 = red; when the same value
 * repeats, black is shown instead so the camera sees a change. Characters are
 * sent as 7 bits, least significant first.
 */
export function colorFlashSequence(passkey) {
  const steps = [];
  let prev = "black";
  const bit = (value, ms = FLASH_BIT_MS) => {
    let color = "black";
    if (value) {
      if (prev !== "blue") color = "blue";
    } else if (prev !== "red") {
      color = "red";
    }
    prev = color;
    steps.push({ color, ms });
  };
  const chars = (text) => {
    for (const ch of text) {
      const code = ch.charCodeAt(0);
      for (let i = 0; i < 7; i++) bit((code >> i) & 1);
    }
  };
  const message = `A\r\r\r\r${passkey}`;
  chars("\n".repeat(19));
  chars("\x02");
  chars(message);
  chars("\x1f");
  const crc = crc16(message);
  // The official app holds the last two CRC bits longer.
  for (let i = 0; i < 16; i++) bit((crc >> i) & 1, i >= 14 ? FLASH_LAST_BIT_MS : FLASH_BIT_MS);
  return steps;
}

/** Wi-Fi password rules shown in Brinno's "User account / Wi-Fi password format". */
export function validPasskey(passkey) {
  if (passkey.length === 0) return true; // open network
  if (passkey.length > 63) return false;
  const first = /^[0-9A-Za-z_-]$/;
  const middle = /^[0-9A-Za-z_\-!#;() ]$/;
  const last = /^[0-9A-Za-z_\-!#;]$/;
  if (!first.test(passkey[0])) return false;
  if (passkey.length > 1 && !last.test(passkey[passkey.length - 1])) return false;
  for (const ch of passkey.slice(1, -1)) if (!middle.test(ch)) return false;
  return true;
}
