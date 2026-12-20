// SPDX-License-Identifier: MIT
// The app server's console. Every value goes into the page as text (textContent, value), never
// as HTML. The token, when this computer isn't the server, is kept for the browser tab only.
"use strict";

const $ = (id) => document.getElementById(id);
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
let state = null;
let eventCount = 0;

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v);
  }
  for (const c of children) e.append(c);
  return e;
}

function headers(json) {
  const h = {};
  const token = sessionStorage.getItem("lapinlibre-token");
  if (token) h["X-LapinLibre-Token"] = token;
  if (json) h["Content-Type"] = "application/json";
  return h;
}

async function api(path, body) {
  const options = body === undefined ? { headers: headers(false) }
    : { method: "POST", headers: headers(true), body: JSON.stringify(body) };
  const r = await fetch("/admin/api/" + path, options);
  if (r.status === 401 || r.status === 403) {
    const data = await r.json().catch(() => ({}));
    showLogin(data.error || "refused");
    throw new Error(data.error || "refused");
  }
  const data = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
  if (!r.ok || data.ok === false) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

function say(id, text, bad = false) {
  const p = $(id);
  p.textContent = text;
  p.classList.toggle("bad", bad);
}

function showLogin(why) {
  $("login").hidden = false;
  document.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = true; });
  say("login-result", why, true);
}

// ---- navigation ----

function show(view) {
  document.querySelectorAll("#side button[data-view]").forEach((b) => {
    b.setAttribute("aria-current", String(b.dataset.view === view));
  });
  document.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== view; });
  location.hash = view;
}

// ---- dashboard ----

function renderDash() {
  const r = state.rabbit;
  $("dash-rabbit").textContent = r.logged_in ? "Connected" : r.connected ? "Logging in…" : "Not connected";
  $("dash-rabbit").className = "big " + (r.logged_in ? "ok" : "bad");
  $("dash-rabbit-detail").textContent = r.logged_in
    ? `From ${r.address}${r.interactive ? ", in interactive mode" : ""}`
    : "Point the rabbit at this computer (its page, Settings › Server).";
  const s = state.settings;
  $("dash-settings").textContent = `Language ${s.lang || "not set"} · time zone ${s.timezone || "not set"}`;
  $("dash-file").textContent = state.settings_file ? state.settings_file : "No settings file: start the server with --settings FILE to save changes.";
  $("dash-apps").textContent = String(state.apps.length);
  $("dash-apps-detail").textContent = state.apps.map((a) => a.name).join(", ") || "The applications folder is empty.";
  $("foot").textContent = state.token ? "Token set" : "No token: other computers are refused";
}

function addEvents(events) {
  const list = $("events");
  for (const e of events) list.prepend(el("li", { text: e }));
  while (list.children.length > 200) list.lastChild.remove();
  $("events-empty").hidden = list.children.length > 0;
}

// ---- apps and tags ----

let listening = null;  // {row, until}

function instanceRow(app, inst) {
  const field = (k, label, value, extra = {}) =>
    el("label", {}, label, el("input", { value: value || "", "data-k": k, oninput: markApps, ...extra }));
  const params = Object.entries(inst.params || {}).map(([k, v]) => `${k}=${v}`).join("; ");
  const row = el("div", { class: "inst" });
  row.dataset.uuid = inst.uuid || "";
  const tag = el("input", { value: inst.rfid || "", "data-k": "rfid", maxLength: 16, spellcheck: false,
                            placeholder: "none", oninput: markApps });
  const learn = el("button", { type: "button", class: "small", text: "Learn", title: "Put the tag on the rabbit's nose within 30 s",
                               onclick: () => learnTag(row, tag) });
  row.append(
    field("name", "Instance", inst.name, { maxLength: 40, required: true }),
    el("label", {}, "Tag", el("span", { class: "tag-cell" }, tag, learn)),
    field("voice", "Words that start it", inst.voice, { maxLength: 80, placeholder: inst.name === "default" ? app.name : `${app.name} ${inst.name}` }),
    field("params", "Parameters (key=value; …)", params),
    el("button", { type: "button", class: "link", text: "Remove", onclick: () => { row.remove(); markApps(); } }),
  );
  return row;
}

function renderApps() {
  const list = $("apps-list");
  list.replaceChildren();
  for (const app of state.apps) {
    const rows = el("div", { "data-app": app.key });
    for (const inst of app.instances) rows.append(instanceRow(app, inst));
    const run = el("select", {}, ...app.instances.map((i) => el("option", { value: i.name, text: i.name })));
    list.append(el("div", { class: "app" },
      el("div", { class: "app-head" },
        el("strong", { text: app.name }),
        el("span", { class: "muted", text: `${app.key} · v${app.version} · ${app.deployment}` }),
        el("span", { class: "grow" }),
        run,
        el("button", { type: "button", class: "small", text: "Start", onclick: () => runApp(app.key, run.value) })),
      rows,
      el("button", { type: "button", class: "link", text: "Add an instance",
                     onclick: () => { rows.append(instanceRow(app, { name: "" })); markApps(); } })));
  }
  if (!state.apps.length) list.append(el("p", { class: "muted", text: "No application in the folder." }));
  $("apps-save").disabled = true;
}

function markApps() {
  $("apps-save").disabled = !state.settings_file;
  say("apps-result", state.settings_file ? "Not saved yet." : "No settings file: changes can't be saved.");
}

function readApps() {
  const apps = {};
  for (const block of document.querySelectorAll("#apps-list [data-app]")) {
    const instances = [];
    for (const row of block.querySelectorAll(".inst")) {
      const v = (k) => row.querySelector(`[data-k="${k}"]`).value.trim();
      const inst = { name: v("name") };
      if (row.dataset.uuid) inst.uuid = row.dataset.uuid;
      if (v("rfid")) inst.rfid = v("rfid").toUpperCase();
      if (v("voice")) inst.voice = v("voice");
      const params = {};
      for (const pair of v("params").split(";")) {
        const at = pair.indexOf("=");
        if (at > 0) params[pair.slice(0, at).trim()] = pair.slice(at + 1).trim();
      }
      if (Object.keys(params).length) inst.params = params;
      instances.push(inst);
    }
    apps[block.dataset.app] = { instances };
  }
  return apps;
}

async function saveApps() {
  $("apps-save").disabled = true;
  try {
    const r = await api("settings", { apps: readApps() });
    say("apps-result", r.pushed.length ? "Saved and sent to the rabbit." : "Saved. The rabbit gets it at its next login.");
    await refresh();
    renderApps();
  } catch (e) {
    say("apps-result", e.message, true);
    $("apps-save").disabled = false;
  }
}

function learnTag(row, input) {
  if (!state.rabbit.logged_in) { say("apps-result", "The rabbit isn't connected.", true); return; }
  document.querySelectorAll(".inst.listening").forEach((r) => r.classList.remove("listening"));
  row.classList.add("listening");
  listening = { row, input, until: Date.now() + 30000 };
  say("apps-result", "Put the tag on the rabbit's nose (30 s). A tag that already starts an instance isn't reported.");
}

function tagSeen(tags) {
  if (!listening) return;
  if (Date.now() > listening.until) {
    listening.row.classList.remove("listening");
    listening = null;
    say("apps-result", "No tag seen.", true);
    return;
  }
  if (tags.length) {
    listening.input.value = tags[tags.length - 1];
    listening.row.classList.remove("listening");
    listening = null;
    markApps();
    say("apps-result", "Tag learned. Save to keep it.");
  }
}

async function runApp(key, instance) {
  try {
    const r = await api("command", { cmd: "run", args: [key, instance] });
    say("apps-result", String(r.result));
  } catch (e) {
    say("apps-result", e.message, true);
  }
}

// ---- schedules ----

function whenCell(s) {
  const kind = el("select", {}, el("option", { value: "weekly", text: "Every week" }), el("option", { value: "every", text: "Every…" }));
  const day = el("select", {}, ...DAYS.map((d, i) => el("option", { value: String(i), text: d })));
  const time = el("input", { type: "time", value: "08:00" });
  const every = el("input", { type: "number", min: 1, max: 10080, value: "60", title: "minutes" });
  const unit = el("span", { class: "muted", text: "minutes" });
  if (s.every) { kind.value = "every"; every.value = String(Math.round(s.every / 60)); }
  if (s.weekly) {
    day.value = String(s.weekly.day % 7);
    time.value = `${String(s.weekly.hour).padStart(2, "0")}:${String(s.weekly.minute).padStart(2, "0")}`;
  }
  const sync = () => { const w = kind.value === "weekly"; day.hidden = time.hidden = !w; every.hidden = unit.hidden = w; };
  kind.addEventListener("change", sync);
  sync();
  const cell = el("span", { class: "when" }, kind, day, time, every, unit);
  cell.read = () => {
    if (kind.value === "every") return { every: Math.max(1, parseInt(every.value, 10) || 60) * 60 };
    const [h, m] = (time.value || "08:00").split(":").map((x) => parseInt(x, 10));
    return { weekly: { day: parseInt(day.value, 10), hour: h, minute: m } };
  };
  return cell;
}

function planRow(s) {
  const app = el("select", {}, ...state.apps.map((a) => el("option", { value: a.key, text: a.name })));
  if (s.app && !state.apps.some((a) => a.key === s.app)) app.append(el("option", { value: s.app, text: `${s.app} (not in the folder)` }));
  const inst = el("select", {});
  const fill = () => {
    const a = state.apps.find((x) => x.key === app.value);
    const names = a ? a.instances.map((i) => i.name) : [];
    if (s.instance && app.value === s.app && !names.includes(s.instance)) names.push(s.instance);
    if (!names.length) names.push("default");
    inst.replaceChildren(...names.map((n) => el("option", { value: n, text: n })));
  };
  if (s.app) app.value = s.app;
  fill();
  if (s.instance) inst.value = s.instance;
  app.addEventListener("change", fill);
  const when = whenCell(s);
  const tr = el("tr", {}, el("td", {}, app), el("td", {}, inst), el("td", {}, when),
    el("td", {}, el("button", { type: "button", class: "link", text: "Remove", onclick: () => { tr.remove(); markPlans(); } })));
  tr.read = () => ({ app: app.value, instance: inst.value || "default", ...when.read() });
  tr.addEventListener("change", markPlans);
  tr.addEventListener("input", markPlans);
  return tr;
}

function renderPlans() {
  const s = state.settings;
  $("plans-list").replaceChildren(...s.schedules.filter((x) => x.weekly || x.every).map(planRow));
  $("plans-lang").value = s.lang;
  $("plans-zone").value = s.timezone;
  $("plans-sounds").checked = s.playsounds !== false;
  const days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const pad = (n) => String(n).padStart(2, "0");
  $("plans-wakeup").textContent = s.wakeup.length
    ? s.wakeup.map((w) => `${days[w.day % 7]} ${pad(w.wake[0])}:${pad(w.wake[1])}–${pad(w.sleep[0])}:${pad(w.sleep[1])}`).join(" · ")
    : "None in the settings file: the rabbit keeps its own (its page, Clock).";
  $("plans-save").disabled = true;
}

function markPlans() {
  $("plans-save").disabled = !state.settings_file;
  say("plans-result", state.settings_file ? "Not saved yet." : "No settings file: changes can't be saved.");
}

async function savePlans() {
  $("plans-save").disabled = true;
  const body = { schedules: [...$("plans-list").children].map((tr) => tr.read()), playsounds: $("plans-sounds").checked };
  body.lang = $("plans-lang").value.trim();
  body.timezone = $("plans-zone").value.trim();
  try {
    const r = await api("settings", body);
    say("plans-result", r.pushed.length ? "Saved and sent to the rabbit." : "Saved. The rabbit gets it at its next login.");
    await refresh();
    renderPlans();
  } catch (e) {
    say("plans-result", e.message, true);
    $("plans-save").disabled = false;
  }
}

// ---- voice ----

async function speak(event) {
  event.preventDefault();
  say("voice-result", "Speaking…");
  const body = { text: $("voice-text").value };
  if ($("voice-lang").value.trim()) body.lang = $("voice-lang").value.trim();
  try {
    await api("speak", body);
    say("voice-result", "Done.");
  } catch (e) {
    say("voice-result", e.message, true);
  }
}

let audioUrl = null;
async function renderVoice() {
  $("voice-none").hidden = state.asr_last;
  $("voice-audio").hidden = !state.asr_last;
  if (!state.asr_last) return;
  const r = await fetch("/admin/api/asr-last.wav", { headers: headers(false) });
  if (!r.ok) return;
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  audioUrl = URL.createObjectURL(await r.blob());
  $("voice-audio").src = audioUrl;
}

// ---- assistant ----

const TOOL_NAMES = { music: "Music and radio", ears_led: "Ears and nose", timer: "Timer", weather: "Weather", home: "Home Assistant" };

function renderAssistant() {
  const a = state.assistant;
  $("as-url").value = a.url;
  $("as-model").value = a.model;
  $("as-key").value = "";
  $("as-key").placeholder = a.api_key_set ? "set: type a new one to change it" : "none";
  $("as-instructions").value = a.instructions;
  $("as-length").value = a.length;
  $("as-relisten").value = String(a.relisten);
  if (!$("as-relisten").value) $("as-relisten").append(el("option", { value: String(a.relisten), text: `${a.relisten} seconds`, selected: true }));
  $("as-tools").replaceChildren(...a.all_tools.map((t) => el("label", { class: "check" },
    el("input", { type: "checkbox", value: t, checked: a.tools.includes(t) }), TOOL_NAMES[t] || t)));
  $("as-save").disabled = true;
}

function markAssistant() {
  $("as-save").disabled = !state.settings_file;
  say("as-result", state.settings_file ? "Not saved yet." : "No settings file: changes can't be saved.");
}

async function saveAssistant() {
  $("as-save").disabled = true;
  const body = {
    url: $("as-url").value.trim(), model: $("as-model").value.trim(), instructions: $("as-instructions").value,
    length: $("as-length").value, relisten: parseInt($("as-relisten").value, 10) || 0,
    tools: [...$("as-tools").querySelectorAll("input:checked")].map((i) => i.value),
  };
  if ($("as-key").value) body.api_key = $("as-key").value;
  try {
    await api("settings", { assistant: body });
    say("as-result", "Saved.");
    await refresh();
    renderAssistant();
  } catch (e) {
    say("as-result", e.message, true);
    $("as-save").disabled = false;
  }
}

async function tryAssistant(event) {
  event.preventDefault();
  $("as-answer").textContent = "…";
  $("as-meta").textContent = "";
  try {
    const r = await api("assistant/try", { text: $("as-question").value });
    $("as-answer").textContent = r.text || "(no text)";
    $("as-meta").textContent = `${r.model} · ${r.seconds} s`;
  } catch (e) {
    $("as-answer").textContent = "";
    $("as-meta").textContent = e.message;
  }
}

// ---- home automation ----

const MQTT_FIELDS = { host: "mq-host", port: "mq-port", username: "mq-username", prefix: "mq-prefix",
  discovery: "mq-discovery", name: "mq-name", rabbit_url: "mq-rabbit-url" };

function renderMqtt() {
  const m = state.mqtt;
  for (const [k, id] of Object.entries(MQTT_FIELDS)) $(id).value = m[k] === undefined ? "" : String(m[k]);
  for (const [k, id] of [["password", "mq-password"], ["rabbit_password", "mq-rabbit-password"]]) {
    $(id).value = "";
    $(id).placeholder = m[k + "_set"] ? "set: type a new one to change it" : "none";
  }
  const status = !m.installed ? "paho-mqtt isn't installed (pip install paho-mqtt)"
    : !m.host ? "Off: no broker" : m.connected ? `Connected to ${m.host}` : `Not connected to ${m.host}`;
  $("mq-status").textContent = status;
  $("mq-status").className = "big " + (m.connected ? "ok" : m.host ? "bad" : "");
  $("mq-save").disabled = true;
}

function markMqtt() {
  $("mq-save").disabled = !state.settings_file;
  say("mq-result", state.settings_file ? "Not saved yet." : "No settings file: changes can't be saved.");
}

async function saveMqtt() {
  $("mq-save").disabled = true;
  const body = {};
  for (const [k, id] of Object.entries(MQTT_FIELDS)) body[k] = $(id).value.trim();
  body.port = parseInt(body.port, 10) || 1883;
  body.password = $("mq-password").value;
  body.rabbit_password = $("mq-rabbit-password").value;
  try {
    await api("settings", { mqtt: body });
    say("mq-result", "Saved.");
    setTimeout(() => refresh().then(renderMqtt), 1500);
  } catch (e) {
    say("mq-result", e.message, true);
    $("mq-save").disabled = false;
  }
}

// ---- security ----

function renderSecurity() {
  $("sec-token").textContent = state.token || "none";
  $("sec-copy").disabled = !state.token;
  const u = state.update;
  $("sec-update").textContent = u ? `${u.version || "?"} (build ${u.build_id}), ${(u.size / 1048576).toFixed(1)} MB` : "None.";
}

async function newToken() {
  if (state.token && !confirm("A new token? The rabbit is refused until it has the new one too.")) return;
  try {
    const r = await api("token", {});
    if (sessionStorage.getItem("lapinlibre-token")) sessionStorage.setItem("lapinlibre-token", r.token);
    await refresh();
    renderSecurity();
    say("sec-result", "Saved. Give the rabbit the new token (its page, Settings › Token).");
  } catch (e) {
    say("sec-result", e.message, true);
  }
}

async function download() {
  try {
    const r = await fetch("/admin/api/settings.json", { headers: headers(false) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`);
    const url = URL.createObjectURL(await r.blob());
    el("a", { href: url, download: "settings.json" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  } catch (e) {
    say("sec-result", e.message, true);
  }
}

// ---- loop ----

async function refresh() {
  state = await api("state");
  renderDash();
}

async function poll() {
  try {
    const r = await api(`events?since=${eventCount}`);
    eventCount = r.count;
    addEvents(r.events);
    tagSeen(r.tags);
  } catch (e) { /* shown by the next refresh */ }
}

async function start() {
  try {
    await refresh();
  } catch (e) {
    return;
  }
  $("login").hidden = true;
  eventCount = state.event_count;
  addEvents(state.events);
  renderApps();
  renderPlans();
  renderSecurity();
  renderAssistant();
  renderMqtt();
  renderVoice();
  show((location.hash || "#dash").slice(1).replace(/[^a-z]/g, "") || "dash");
  setInterval(poll, 2000);
  setInterval(() => refresh().then(() => { renderVoice(); }).catch(() => {}), 15000);
}

document.addEventListener("DOMContentLoaded", () => {
  $("side").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-view]");
    if (b && state) show(b.dataset.view);
  });
  $("login-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sessionStorage.setItem("lapinlibre-token", $("login-token").value.trim());
    start();
  });
  $("apps-save").addEventListener("click", saveApps);
  $("apps-reload").addEventListener("click", async () => {
    try { await api("command", { cmd: "reload" }); } catch (e) { say("apps-result", e.message, true); }
    await refresh(); renderApps(); renderPlans();
  });
  $("plans-add").addEventListener("click", () => {
    if (!state.apps.length) return;
    $("plans-list").append(planRow({ app: state.apps[0].key }));
    markPlans();
  });
  $("plans-save").addEventListener("click", savePlans);
  for (const id of ["plans-lang", "plans-zone", "plans-sounds"]) $(id).addEventListener("input", markPlans);
  $("voice-form").addEventListener("submit", speak);
  $("sec-new").addEventListener("click", newToken);
  for (const id of ["as-url", "as-model", "as-key", "as-instructions", "as-length", "as-relisten", "as-tools"]) {
    $(id).addEventListener("input", markAssistant);
    $(id).addEventListener("change", markAssistant);
  }
  $("as-save").addEventListener("click", saveAssistant);
  for (const id of [...Object.values(MQTT_FIELDS), "mq-password", "mq-rabbit-password"]) $(id).addEventListener("input", markMqtt);
  $("mq-save").addEventListener("click", saveMqtt);
  $("as-try").addEventListener("submit", tryAssistant);
  $("sec-copy").addEventListener("click", () => navigator.clipboard.writeText(state.token).then(() => say("sec-result", "Copied.")));
  $("sec-download").addEventListener("click", download);
  start();
});
