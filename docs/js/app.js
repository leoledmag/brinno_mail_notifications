// Brinno DUO web: user interface (hash routes, no framework).

import {
  BrinnoCloud,
  CamServer,
  FLASH_COLORS,
  colorFlashSequence,
  validPasskey,
} from "./brinno.js";

const storage = (() => {
  try {
    localStorage.setItem("brinnoduo.test", "1");
    localStorage.removeItem("brinnoduo.test");
    return localStorage;
  } catch {
    return null;
  }
})();

const cloud = new BrinnoCloud(storage);
const state = {
  cameras: [],
  profile: {},
  selected: storage?.getItem("brinnoduo.camera") || null,
  server: null, // open CamServer session
  serverCamera: null,
  loaded: false,
};

const $ = (sel, root = document) => root.querySelector(sel);
const view = $("#view");

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

function render(...nodes) {
  view.replaceChildren(...nodes);
  window.scrollTo(0, 0);
}

function toast(message, kind = "info") {
  const t = h("div", { class: `toast ${kind}`, role: "status" }, message);
  document.body.append(t);
  setTimeout(() => t.remove(), kind === "error" ? 7000 : 3500);
}

function busy(button, fn) {
  return async (ev) => {
    ev?.preventDefault?.();
    const label = button?.textContent;
    if (button) {
      button.disabled = true;
      button.textContent = "…";
    }
    try {
      await fn();
    } catch (err) {
      console.error(err);
      toast(err.message || String(err), "error");
    } finally {
      if (button && button.isConnected) {
        button.disabled = false;
        button.textContent = label;
      }
    }
  };
}

function go(route) {
  if (location.hash === `#${route}`) router();
  else location.hash = route;
}

function header(title, back = null) {
  return h(
    "header",
    { class: "bar" },
    back ? h("button", { class: "icon", "aria-label": "Atrás", onclick: () => go(back) }, "‹") : h("span"),
    h("h1", {}, title),
    cloud.loggedIn ? h("button", { class: "icon", "aria-label": "Ajustes", onclick: () => go("/settings") }, "⚙") : h("span"),
  );
}

function selectedCamera() {
  return state.cameras.find((c) => c.id === state.selected) || state.cameras[0] || null;
}

function selectCamera(id) {
  state.selected = id;
  storage?.setItem("brinnoduo.camera", id);
}

function notificationEmail() {
  return (state.profile.emailForNotifications || "").trim() || cloud.email || "";
}

async function loadAccount() {
  const [cameras, profile] = await Promise.all([cloud.cameras(), cloud.profile().catch(() => ({}))]);
  state.cameras = cameras;
  state.profile = profile || {};
  state.loaded = true;
  if (!cameras.some((c) => c.id === state.selected) && cameras[0]) selectCamera(cameras[0].id);
}

async function camServer(camera) {
  if (state.server && state.server.open && state.serverCamera === camera.id) return state.server;
  closeServer();
  const server = new CamServer({ cameraId: camera.id, email: notificationEmail(), csHostname: camera.csHostname });
  await server.connect();
  state.server = server;
  state.serverCamera = camera.id;
  return server;
}

function closeServer() {
  if (state.server) state.server.close();
  state.server = null;
  state.serverCamera = null;
}

function jpegUrl(bytes) {
  return URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
}

// ---------------------------------------------------------------------------
// Views
// ---------------------------------------------------------------------------

function viewLogin() {
  const email = h("input", { type: "email", name: "email", autocomplete: "username", required: true, placeholder: "tu@correo.com" });
  const pass = h("input", { type: "password", name: "password", autocomplete: "current-password", required: true });
  const button = h("button", { type: "submit", class: "primary" }, "Entrar");
  const form = h(
    "form",
    { class: "card" },
    h("label", {}, "Correo", email),
    h("label", {}, "Contraseña", pass),
    button,
    h(
      "p",
      { class: "links" },
      h("a", { href: "#/register" }, "Crear una cuenta"),
      " · ",
      h("a", { href: "#/reset" }, "He olvidado la contraseña"),
    ),
  );
  form.addEventListener(
    "submit",
    busy(button, async () => {
      await cloud.login(email.value.trim(), pass.value);
      await loadAccount();
      go("/");
    }),
  );
  render(
    header("Brinno DUO"),
    h("main", {}, h("p", { class: "intro" }, "Inicia sesión con la misma cuenta que usas en la app Brinno DUO."), form, privacyNote()),
  );
}

function privacyNote() {
  return h(
    "p",
    { class: "small" },
    "Esta web habla directamente con los servidores de Brinno desde tu navegador. No hay ningún servidor intermedio: tu contraseña solo se envía a Firebase (Google), que es lo que usa la app oficial.",
  );
}

function viewRegister() {
  const email = h("input", { type: "email", required: true, autocomplete: "username" });
  const pass = h("input", { type: "password", required: true, minlength: 6, autocomplete: "new-password" });
  const button = h("button", { type: "submit", class: "primary" }, "Crear cuenta");
  const form = h("form", { class: "card" }, h("label", {}, "Correo", email), h("label", {}, "Contraseña", pass), button);
  form.addEventListener(
    "submit",
    busy(button, async () => {
      await cloud.register(email.value.trim(), pass.value);
      await loadAccount();
      toast("Cuenta creada");
      go("/");
    }),
  );
  render(
    header("Crear cuenta", "/login"),
    h(
      "main",
      {},
      h("p", { class: "intro" }, "Este correo sirve para recuperar la contraseña. Brinno no lo usa para nada más."),
      form,
    ),
  );
}

function viewReset() {
  const email = h("input", { type: "email", required: true });
  const button = h("button", { type: "submit", class: "primary" }, "Enviar");
  const form = h("form", { class: "card" }, h("label", {}, "Correo", email), button);
  form.addEventListener(
    "submit",
    busy(button, async () => {
      await cloud.resetPassword(email.value.trim());
      toast("Te hemos enviado un correo para cambiar la contraseña");
      go("/login");
    }),
  );
  render(header("Cambiar contraseña", "/login"), h("main", {}, form));
}

function cameraCard(cam) {
  const active = cam.id === selectedCamera()?.id;
  return h(
    "div",
    { class: `card camera ${active ? "active" : ""}`, onclick: () => (selectCamera(cam.id), viewMain()) },
    h(
      "div",
      { class: "row" },
      h("strong", {}, cam.name),
      h("span", { class: `pill ${cam.connected ? "ok" : ""}` }, cam.connected ? "Conectada" : "Sin conexión"),
    ),
    h(
      "div",
      { class: "meta" },
      `Batería: ${cam.battery ?? "?"}${cam.battery !== null ? "%" : ""}`,
      " · ",
      `ID: ${cam.id}`,
      cam.firmware ? ` · Firmware ${cam.firmware}` : "",
    ),
    cam.lastContact ? h("div", { class: "meta" }, `Último contacto: ${cam.lastContact}`) : null,
  );
}

async function viewMain() {
  closeServer();
  if (!state.loaded) {
    render(header("Brinno DUO"), h("main", {}, h("p", { class: "intro" }, "Cargando…")));
    try {
      await loadAccount();
    } catch (err) {
      toast(err.message, "error");
    }
  }
  const cam = selectedCamera();
  const refresh = h("button", { class: "ghost" }, "Actualizar");
  refresh.addEventListener(
    "click",
    busy(refresh, async () => {
      await loadAccount();
      viewMain();
    }),
  );
  render(
    header("Brinno DUO"),
    h(
      "main",
      {},
      state.cameras.length
        ? h("section", {}, h("h2", {}, "Tus cámaras"), ...state.cameras.map(cameraCard))
        : h("p", { class: "intro" }, "Todavía no tienes cámaras en esta cuenta."),
      cam
        ? h(
            "section",
            { class: "actions" },
            h("button", { class: "primary big", onclick: () => go("/live") }, "▶ En directo"),
            h("button", { onclick: () => go("/sd") }, "Tarjeta SD"),
            h("button", { onclick: () => go("/edit") }, "Editar cámara"),
            h("button", { onclick: () => go("/wifi") }, "Configurar Wi‑Fi"),
          )
        : null,
      h("section", { class: "actions" }, h("button", { onclick: () => go("/add") }, "+ Añadir cámara"), refresh),
    ),
  );
}

function viewLive() {
  const cam = selectedCamera();
  if (!cam) return go("/");
  const img = h("img", { class: "player", alt: "Vista en directo", src: "img/camera.svg" });
  const stats = h("div", { class: "meta" }, "Pulsa ▶ para empezar");
  const play = h("button", { class: "primary big" }, "▶ Empezar");
  const shoot = h("button", {}, "Hacer fotos");
  let running = false;
  let frames = 0;
  let bytes = 0;
  let started = 0;
  let lastUrl = null;

  const stop = () => {
    running = false;
    state.server?.stopLive();
    play.textContent = "▶ Empezar";
  };

  play.addEventListener("click", async () => {
    if (running) return stop();
    running = true;
    play.textContent = "■ Parar";
    stats.textContent = "Conectando con la cámara…";
    frames = 0;
    bytes = 0;
    started = Date.now();
    try {
      const server = await camServer(cam);
      stats.textContent = "Esperando imagen…";
      await server.live((jpeg) => {
        frames += 1;
        bytes += jpeg.length;
        const url = jpegUrl(jpeg);
        img.src = url;
        if (lastUrl) URL.revokeObjectURL(lastUrl);
        lastUrl = url;
        const secs = Math.max(1, (Date.now() - started) / 1000);
        stats.textContent = `${frames} fotogramas · ${Math.round((bytes * 8) / secs / 1000)} kbit/s`;
      });
      if (running) stats.textContent = "La cámara ha terminado la emisión";
    } catch (err) {
      if (running) {
        stats.textContent = err.message;
        toast(err.message, "error");
      }
    } finally {
      running = false;
      play.textContent = "▶ Empezar";
    }
  });

  shoot.addEventListener(
    "click",
    busy(shoot, async () => {
      if (running) stop();
      const server = await camServer(cam);
      await server.takePictures();
      toast("La cámara ha hecho las fotos");
    }),
  );

  const onLeave = () => {
    stop();
    window.removeEventListener("hashchange", onLeave);
  };
  window.addEventListener("hashchange", onLeave);

  render(
    header(cam.name, "/"),
    h("main", {}, h("div", { class: "player-wrap" }, img), stats, h("section", { class: "actions" }, play, shoot)),
  );
}

async function viewSd() {
  const cam = selectedCamera();
  if (!cam) return go("/");
  render(header("Tarjeta SD", "/"), h("main", {}, h("p", { class: "intro" }, "Leyendo la lista de archivos de la cámara…")));
  let days;
  try {
    const server = await camServer(cam);
    days = await server.dirList();
  } catch (err) {
    toast(err.message, "error");
    render(header("Tarjeta SD", "/"), h("main", {}, h("p", { class: "intro" }, err.message)));
    return;
  }
  if (location.hash !== "#/sd") return;
  const list = days.length
    ? days.map((day) =>
        h(
          "section",
          { class: "card" },
          h("h2", {}, day.date || String(day.dname)),
          h(
            "div",
            { class: "events" },
            ...(day.events || []).map((ev) =>
              h("button", { onclick: () => go(`/capture/${day.dname}/${ev.fname}`) }, ev.time || String(ev.fname)),
            ),
          ),
        ),
      )
    : [h("p", { class: "intro" }, "No hay archivos en la tarjeta.")];
  render(header("Tarjeta SD", "/"), h("main", {}, ...list));
}

async function viewCapture(dname, fname) {
  const cam = selectedCamera();
  if (!cam) return go("/");
  const grid = h("div", { class: "grid" });
  render(header("Fotos", "/sd"), h("main", {}, h("p", { class: "intro" }, "Descargando fotos…"), grid));
  try {
    const server = await camServer(cam);
    const frames = await server.captureSequence(dname, fname);
    if (!frames.length) toast("Este evento no tiene fotos", "error");
    grid.replaceChildren(...frames.map((f, i) => h("a", { href: jpegUrl(f), download: `${dname}-${fname}-${i + 1}.jpg` }, h("img", { src: jpegUrl(f), alt: `Foto ${i + 1}` }))));
    $(".intro", view)?.remove();
  } catch (err) {
    toast(err.message, "error");
  }
}

function viewAdd() {
  const mac = h("input", { required: true, maxlength: 12, minlength: 12, pattern: "[0-9A-Fa-f]{12}", autocapitalize: "characters", autocomplete: "off" });
  const name = h("input", { required: true, maxlength: 30, pattern: "[0-9a-zA-Z \\-]*" });
  const button = h("button", { type: "submit", class: "primary" }, "Guardar");
  const form = h(
    "form",
    { class: "card" },
    h("label", {}, "ID de la cámara (MAC, 12 caracteres 0‑9 A‑F)", mac),
    h("label", {}, "Nombre", name),
    button,
  );
  form.addEventListener(
    "submit",
    busy(button, async () => {
      await cloud.addCamera(mac.value.trim(), name.value.trim());
      await loadAccount();
      selectCamera(mac.value.trim().toUpperCase());
      toast("Cámara añadida. Ahora configura su Wi‑Fi.");
      go("/wifi");
    }),
  );
  render(header("Añadir cámara", "/"), h("main", {}, form));
}

function viewEdit() {
  const cam = selectedCamera();
  if (!cam) return go("/");
  const name = h("input", { required: true, maxlength: 30, pattern: "[0-9a-zA-Z \\-]*", value: cam.name });
  const save = h("button", { type: "submit", class: "primary" }, "Guardar");
  const remove = h("button", { type: "button", class: "danger" }, "Quitar de mi cuenta");
  const form = h("form", { class: "card" }, h("label", {}, "Nombre", name), save);
  form.addEventListener(
    "submit",
    busy(save, async () => {
      await cloud.renameCamera(cam.id, name.value.trim());
      await loadAccount();
      toast("Guardado");
      go("/");
    }),
  );
  remove.addEventListener(
    "click",
    busy(remove, async () => {
      if (!confirm(`¿Quitar ${cam.name} (${cam.id}) de tu cuenta?`)) return;
      await cloud.removeCamera(cam.id);
      await loadAccount();
      go("/");
    }),
  );
  render(header("Editar cámara", "/"), h("main", {}, h("p", { class: "meta" }, `ID: ${cam.id}`), form, h("section", { class: "actions" }, h("button", { onclick: () => go("/wifi") }, "Cambiar Wi‑Fi"), remove)));
}

function viewWifi() {
  const pass = h("input", { type: "text", maxlength: 63, autocomplete: "off", autocapitalize: "none", spellcheck: "false" });
  const hint = h("div", { class: "meta" }, "");
  const button = h("button", { type: "submit", class: "primary" }, "Continuar");
  const check = () => {
    hint.textContent = validPasskey(pass.value)
      ? ""
      : "Solo 0‑9 A‑Z a‑z - _ ; dentro también ! # ; ( ) y espacio; al final también ! # ;";
  };
  pass.addEventListener("input", check);
  const form = h("form", { class: "card" }, h("label", {}, "Contraseña de tu Wi‑Fi", pass), hint, button);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (!validPasskey(pass.value)) return check();
    if (!pass.value && !confirm("La contraseña está vacía. ¿Es correcto?")) return;
    state.passkey = pass.value;
    go("/wifi/send");
  });
  render(
    header("Wi‑Fi de la cámara", "/"),
    h(
      "main",
      {},
      h(
        "ol",
        { class: "card steps" },
        h("li", {}, "Apaga la cámara con el interruptor del lateral derecho."),
        h("li", {}, "Mantén pulsado el botón principal mientras subes el interruptor de encendido."),
        h("li", {}, "Sigue pulsando mientras arranca. Tras el logo de Brinno, la cámara busca redes Wi‑Fi (la más fuerte primero)."),
        h("li", {}, "Selecciona tu red en la cámara y escribe aquí su contraseña."),
      ),
      form,
      h("p", { class: "small" }, "Si la lista desaparece de la cámara, repite los pasos. No elijas una red de 5 GHz: la cámara solo usa 2,4 GHz."),
    ),
  );
}

function viewWifiSend() {
  if (state.passkey === undefined) return go("/wifi");
  const start = h("button", { class: "primary big" }, "Transmitir");
  start.addEventListener("click", () => flash(state.passkey));
  render(
    header("Transmitir", "/wifi"),
    h(
      "main",
      {},
      h(
        "ol",
        { class: "card steps" },
        h("li", {}, "Sube el brillo de la pantalla al máximo."),
        h("li", {}, "Pulsa el botón principal de la cámara para que empiece a recibir los destellos."),
        h("li", {}, "Pon la cámara delante de esta pantalla, de modo que vea los colores."),
        h("li", {}, "Pulsa «Transmitir»: tras una cuenta atrás de 5 s la pantalla parpadeará unos 10 segundos."),
      ),
      start,
    ),
  );
}

async function flash(passkey) {
  const overlay = h("div", { class: "flash" }, h("div", { class: "count" }, "5"));
  document.body.append(overlay);
  try {
    await overlay.requestFullscreen?.();
  } catch {
    /* not available */
  }
  let wakeLock = null;
  try {
    wakeLock = await navigator.wakeLock?.request("screen");
  } catch {
    /* ignore */
  }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  for (let i = 5; i > 0; i--) {
    overlay.firstChild.textContent = String(i);
    await sleep(1000);
  }
  overlay.firstChild.textContent = "";
  overlay.style.background = FLASH_COLORS.black;
  // Drive the colours with absolute deadlines so timing does not drift.
  let t = performance.now();
  for (const step of colorFlashSequence(passkey)) {
    overlay.style.background = FLASH_COLORS[step.color];
    t += step.ms;
    await sleep(Math.max(0, t - performance.now()));
  }
  overlay.style.background = FLASH_COLORS.black;
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
  } catch {
    /* ignore */
  }
  wakeLock?.release?.();
  overlay.remove();
  if (confirm("Mensaje enviado. ¿Repetir la transmisión?")) flash(passkey);
  else go("/");
}

async function viewSettings() {
  if (!state.loaded) {
    try {
      await loadAccount();
    } catch (err) {
      toast(err.message, "error");
    }
  }
  const email = h("input", { type: "email", value: state.profile.emailForNotifications || "" });
  const save = h("button", { type: "submit", class: "primary" }, "Guardar");
  const form = h(
    "form",
    { class: "card" },
    h("label", {}, "Correo de notificaciones", email),
    h("p", { class: "small" }, "Cuando la cámara detecta actividad, envía un correo con varias fotos a esta dirección. Déjalo vacío para desactivarlo."),
    save,
  );
  form.addEventListener(
    "submit",
    busy(save, async () => {
      await cloud.saveProfile({ emailForNotifications: email.value.trim() });
      state.profile = await cloud.profile();
      toast("Guardado");
    }),
  );
  const logout = h("button", { class: "danger" }, "Cerrar sesión");
  logout.addEventListener("click", () => {
    closeServer();
    cloud.logout();
    state.cameras = [];
    state.profile = {};
    state.loaded = false;
    go("/login");
  });
  render(
    header("Ajustes", "/"),
    h(
      "main",
      {},
      h("p", { class: "meta" }, `Sesión iniciada como ${cloud.email || "?"}`),
      form,
      h("section", { class: "actions" }, logout),
      h("p", { class: "small" }, "Proyecto no oficial, sin relación con Brinno. Código: ", h("a", { href: "https://github.com/leoledmag/brinno_mail_notifications/tree/main/docs" }, "GitHub"), "."),
    ),
  );
}

// ---------------------------------------------------------------------------
// Router
// ---------------------------------------------------------------------------

async function ensureLoaded() {
  if (!state.loaded) {
    try {
      await loadAccount();
    } catch (err) {
      toast(err.message, "error");
    }
  }
}

async function router() {
  const route = location.hash.replace(/^#/, "") || "/";
  const publicRoutes = ["/login", "/register", "/reset"];
  if (!cloud.loggedIn && !publicRoutes.includes(route)) return go("/login");
  if (cloud.loggedIn && publicRoutes.includes(route)) return go("/");
  if (cloud.loggedIn && !publicRoutes.includes(route) && route !== "/" && route !== "/settings") await ensureLoaded();
  const capture = /^\/capture\/(\d+)\/(\d+)$/.exec(route);
  if (capture) return viewCapture(capture[1], capture[2]);
  const routes = {
    "/login": viewLogin,
    "/register": viewRegister,
    "/reset": viewReset,
    "/": viewMain,
    "/live": viewLive,
    "/sd": viewSd,
    "/add": viewAdd,
    "/edit": viewEdit,
    "/wifi": viewWifi,
    "/wifi/send": viewWifiSend,
    "/settings": viewSettings,
  };
  (routes[route] || viewMain)();
}

window.addEventListener("hashchange", router);
router();
