// Tests for docs/js/brinno.js (the web client). Run: npm install && npm test
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { WebSocketServer } from "ws";
import {
  BrinnoCloud,
  CamServer,
  cameraServerUrl,
  colorFlashSequence,
  crc16,
  validPasskey,
} from "../docs/js/brinno.js";

const CAMERA = "AABBCCDDEEFF";
const EMAIL = "door@example.com";
const JPEG = (n) => new Uint8Array([0xff, 0xd8, n, n, 0xff, 0xd9]);
const trailer = (status, uid) => {
  const b = Buffer.alloc(8);
  b.writeUInt32LE(status, 0);
  b.writeUInt32LE(uid, 4);
  return b;
};

let wss;
let url;
const seen = [];

before(async () => {
  wss = new WebSocketServer({ port: 0, host: "127.0.0.1" });
  await new Promise((r) => wss.on("listening", r));
  url = `ws://127.0.0.1:${wss.address().port}`;
  wss.on("connection", (ws) => {
    let timer = null;
    ws.on("message", (data) => {
      const buf = Buffer.from(data);
      const uid = buf.readUInt32LE(0);
      const cmd = uid & 31;
      seen.push(cmd);
      if (cmd === 1) {
        const cam = buf.subarray(4, 37).toString("latin1").replace(/\0+$/, "");
        const mail = buf.subarray(37, 77).toString("latin1").replace(/\0+$/, "");
        ws.send(Buffer.concat([Buffer.from([1]), trailer(cam === CAMERA && mail === EMAIL ? 0 : 5, uid)]));
      } else if (cmd === 2) {
        let n = 0;
        timer = setInterval(() => ws.send(Buffer.concat([Buffer.from(JPEG(n++)), trailer(0, uid)])), 10);
      } else if (cmd === 3) {
        clearInterval(timer);
      } else if (cmd === 4) {
        const list = { dirListV2: { days: [{ dname: 1, events: [{ fname: 5 }, { fname: 9 }] }, { dname: 2, events: [] }] } };
        ws.send(Buffer.concat([Buffer.from(JSON.stringify(list)), trailer(0, uid)]));
      } else if (cmd === 5) {
        assert.equal(buf.readUInt32LE(4), 1);
        assert.equal(buf.readUInt32LE(8) >>> 5, 9);
        assert.equal(buf.readUInt32LE(12), 255);
        for (let i = 0; i < 3; i++) ws.send(Buffer.concat([Buffer.from(JPEG(i)), trailer(0, uid)]));
        ws.send(trailer(0, uid));
      } else if (cmd === 6) {
        ws.send(trailer(0, uid));
      }
    });
    ws.on("close", () => clearInterval(timer));
  });
});

after(() => wss.close());

test("camera server URL selection matches the app", () => {
  assert.equal(cameraServerUrl(null), "wss://phv-wss000.brinno.com:12318");
  assert.equal(cameraServerUrl("x1.cs.my.brinno.com"), "ws://x1.cs.my.brinno.com:12317");
  assert.equal(cameraServerUrl("weird.example.net"), "ws://10178.cs.my.brinno.com:12317");
});

test("live view, pictures, SD card", async () => {
  const server = new CamServer({ cameraId: CAMERA.toLowerCase(), email: EMAIL, url });
  await server.connect();
  const frames = [];
  const done = server.live((f) => {
    frames.push(f);
    if (frames.length === 4) server.stopLive();
  });
  await done;
  assert.equal(frames.length, 4);
  assert.deepEqual([...frames[0]], [...JPEG(0)]);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(seen.slice(0, 3), [1, 2, 3]);

  const days = await server.dirList();
  assert.deepEqual(days.map((d) => d.dname), [2, 1]);
  assert.deepEqual(days[1].events.map((e) => e.fname), [9, 5]);
  const pics = await server.captureSequence(1, 9);
  assert.equal(pics.length, 3);
  await server.takePictures();
  assert.equal(seen.at(-1), 6);
  server.close();
});

test("wrong camera is reported as offline", async () => {
  const server = new CamServer({ cameraId: "000000000000", email: EMAIL, url });
  await assert.rejects(server.connect(), /dormida o desconectada/);
});

test("colour flash encoding", () => {
  assert.equal(crc16("123456789"), 0x29b1); // CRC-16/CCITT-FALSE check value
  const seq = colorFlashSequence("abc");
  // 19 preamble + STX + 8 message + US characters, 7 bits each, + 16 CRC bits
  assert.equal(seq.length, (19 + 1 + 8 + 1) * 7 + 16);
  for (let i = 1; i < seq.length; i++) {
    assert.ok(seq[i].color !== seq[i - 1].color || seq[i].color === "black");
  }
  assert.deepEqual(seq.slice(-2).map((s) => s.ms), [450, 450]);
  assert.ok(validPasskey("Abc def!"));
  assert.ok(!validPasskey(" leading"));
  assert.ok(!validPasskey("trailing("));
  assert.ok(!validPasskey("ñ"));
});

test("Firebase login, cameras and profile through REST", async () => {
  const calls = [];
  globalThis.fetch = async (input, init = {}) => {
    const u = new URL(input);
    calls.push([init.method || "GET", u.pathname, Object.fromEntries(u.searchParams)]);
    const json = (body, status = 200) => ({ ok: status < 400, status, json: async () => body });
    if (u.pathname.endsWith(":signInWithPassword")) {
      const b = JSON.parse(init.body);
      return b.password === "pw"
        ? json({ idToken: "T", refreshToken: "R", localId: "U1", expiresIn: "3600" })
        : json({ error: { message: "INVALID_LOGIN_CREDENTIALS" } }, 400);
    }
    if (u.pathname === "/cameras.json")
      return json({ AABBCCDDEEFF: { cameraID: "AABBCCDDEEFF", cameraName: "Mirilla", userUID: "U1", batteryPercent: "85", isConnected: true } });
    if (u.pathname === "/userProfile/U1.json") return json(init.method === "PATCH" ? {} : { emailForNotifications: EMAIL });
    return json({ error: "not found" }, 404);
  };
  const memory = new Map();
  const store = { getItem: (k) => memory.get(k) ?? null, setItem: (k, v) => memory.set(k, v), removeItem: (k) => memory.delete(k) };
  const cloud = new BrinnoCloud(store);
  await assert.rejects(cloud.login("me@x.com", "bad"), /Correo o contraseña incorrectos/);
  await cloud.login("me@x.com", "pw");
  const cams = await cloud.cameras();
  assert.equal(cams[0].name, "Mirilla");
  assert.equal(cams[0].battery, 85);
  const q = calls.find((c) => c[1] === "/cameras.json")[2];
  assert.equal(q.orderBy, '"userUID"');
  assert.equal(q.equalTo, '"U1"');
  assert.equal(q.auth, "T");
  assert.equal((await cloud.profile()).emailForNotifications, EMAIL);
  // Session survives a reload.
  const again = new BrinnoCloud(store);
  assert.ok(again.loggedIn);
  again.logout();
  assert.equal(memory.size, 0);
});
