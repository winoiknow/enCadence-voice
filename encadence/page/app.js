"use strict";

const $ = id => document.getElementById(id);
const POLL_MS = 5000;
const SERVICE_KINDS = [["llm", "Agents (LLM)", "Add agent"], ["stt", "Speech to text (STT)", "Add speech to text"], ["tts", "Text to speech (TTS)", "Add text to speech"]];
const TYPES = {
  llm: [["hermes", "Hermes"], ["openai-llm", "OpenAI compatible"]], stt: [["openai-stt", "OpenAI compatible"]],
  tts: [["openai-tts", "OpenAI compatible"], ["minimax", "MiniMax"], ["elevenlabs", "ElevenLabs"]],
};
const TOOLS = {
  lookup_contact: "Look up contacts", place_call: ["Make calls", "You confirm each one on the phone"], send_sms: ["Write text messages", "You confirm each one on the phone"],
  music_control: "Control music", navigate: "Start directions", show_map: "Show places on a map", open_url: "Open websites",
  open_app: "Open apps", set_alarm: "Set alarms", set_timer: "Start timers", set_volume: "Change the volume", flashlight: "Use the flashlight",
  calendar_events: ["Read the calendar", "Needs calendar access in the phone's app"], add_calendar_event: ["Add calendar events", "You can cancel each one on the phone"],
  read_notifications: ["Read notifications", "Includes other people's messages. Needs notification access in the phone's app"],
  reply_to_notification: ["Answer messages", "You can cancel each one on the phone"],
  read_screen: ["Read the screen", "Only its text, when asked about it. Needs to be turned on in the phone's app"],
  control_screen: ["Control apps (experimental)", "Use at your own risk: it can tap the wrong thing. Only in apps chosen in the phone's app. You confirm anything that could send, buy or delete"],
};
const DONE = { lookup_contact: "Looked up a contact", place_call: "Call", send_sms: "Text message", music_control: "Music", navigate: "Directions", show_map: "Map", open_url: "Website",
  open_app: "Opened an app", set_alarm: "Alarm", set_timer: "Timer", set_volume: "Volume", flashlight: "Flashlight", calendar_events: "Read the calendar",
  add_calendar_event: "Calendar event", read_notifications: "Read notifications", reply_to_notification: "Reply", read_screen: "Read the screen", control_screen: "Controlled an app" };
const OUTCOMES = {
  ok: "Done", phone_error: "Cancelled or failed", offline: "Phone was offline", not_allowed: "Not allowed", not_its_phone: "Not this agent's phone",
  blocked: "Phone is blocked", rate_limited: "Too many requests", unknown: "Unknown: may have happened", no_answer: "Phone didn't answer",
  no_conversation: "No conversation open", no_code: "No phone in the conversation", unknown_code: "Unknown conversation",
  unsupported: "App doesn't support it", abandoned: "Agent gave up waiting",
};
const PROBLEMS = {
  not_member: "Your account isn't allowed to use this page. Ask an admin to add you to the group.",
  expired: "That sign-in took too long or was started in another window. Please try again.",
  refused: "The sign-in was refused. Please try again.", unreachable: "Can't reach the sign-in service right now. Please try again later.",
  setup: "Single sign-on isn't set up correctly. The console's log says what's wrong.",
  not_ready: "The console hasn't taken over the existing people yet. Please try again in a minute.",
};
const NOT_YET = {
  pending: ["Waiting for approval", "An admin needs to approve your account. This page opens by itself once they do."],
  blocked: ["No access", "An admin hasn't given your account access. If that's a mistake, please ask them."],
};
const SENTENCES = [
  "The train to the coast leaves at a quarter past nine.", "Please turn off the lights in the kitchen before you go.", "I'd like to hear some quiet music while I cook dinner.",
  "Yesterday we walked along the river until the sun went down.", "Can you remind me to call my sister on Thursday afternoon?", "The old bridge was painted bright green last summer.",
  "There are seven apples, three pears and a melon on the table.", "Which road is faster when it rains this hard?", "She keeps the spare keys in a small box under the stairs.",
  "Let's meet at the library, just after the shops close.",
];

let me = { role: null };
let modelsOpen = false;
let timer = 0, visit = 0, drawn = "";
let asking = 0;  // people waiting for approval, for the menu

// Small helpers

function h(tag, props, ...children) {
  const [name, ...classes] = tag.split("."), e = document.createElement(name || "div");
  if (classes.length) e.className = classes.join(" ");
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  e.append(...children.flat(Infinity).filter(c => c != null && c !== false && c !== 0));  // 0: "list.length && …"
  return e;
}

async function api(method, path, body, timeout = 20000) {
  const raw = body instanceof Blob;
  let response;
  try {
    response = await fetch("/api/" + path, {
      method, headers: { "X-Encadence": "console" }, body: raw ? body : body && JSON.stringify(body), signal: AbortSignal.timeout(timeout) });
  } catch { throw Object.assign(new Error("Can't reach the console. Please try again."), { offline: true }); }
  const data = await response.json().catch(() => ({ error: { message: "The console had a problem. Please try again." } }));
  if (response.ok) return data;
  if (response.status === 401 && path !== "session") start();
  throw Object.assign(new Error(data.error.message), data.error, { status: response.status });
}

const get = path => api("GET", path);
const admin = () => me.role === "admin";
const builds = () => admin() || me.role === "builder";
const and = list => list.length > 1 ? list.slice(0, -1).join(", ") + " and " + list.at(-1) : list[0] || "";
const soft = text => h("p.soft", null, text);
const state = (text, kind = "good") => h("p.status." + kind, null, text);
const button = (text, onclick, kind = "") => h("button" + (kind && "." + kind), { type: "button", onclick }, text);
const link = (text, href, kind = "") => h("a.button" + (kind && "." + kind), { href }, text);
const row = (title, lines, ...actions) => h(".row", null, h(".text", null, h("p.title", null, title), lines), h(".buttons", null, actions));
const bar = (title, ...actions) => h(".bar", null, h("h2", null, title), h(".buttons", null, actions));
const section = (title, ...actions) => h(".bar", null, h("h3", null, title), h(".buttons", null, actions));
const empty = text => h(".empty", null, text);
const day = t => new Date(t).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" });
const moment = t => new Date(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

function ago(t) {
  const s = (Date.now() - new Date(t)) / 1000;
  if (s < 90) return "a minute ago";
  if (s < 5400) return `${Math.round(s / 60)} minutes ago`;
  if (s < 172800) return `${Math.max(2, Math.round(s / 3600))} hours ago`;
  return `${Math.round(s / 86400)} days ago`;
}

let ids = 0;
function field(label, value, hint, more = {}) {
  const id = "f" + ++ids, control = more.options
    ? h("select", { id, disabled: more.disabled, "aria-describedby": hint && id + "h" }, more.options.map(([v, text]) => h("option", { value: v, selected: v === value }, text)))
    : h("input", { id, value: value ?? "", autocomplete: "off", "aria-describedby": hint && id + "h", ...more });
  const box = h(".field", null, h("label.name", { for: id }, label), control, hint && h("p.soft", { id: id + "h" }, hint));
  return Object.defineProperty(box, "value", { get: () => control.value });  // read when asked, not now
}

/** Checkboxes or radio buttons. items: [value, text, hint]. all: with a box at the title that ticks or clears the rest. */
function choices(title, items, chosen, { type = "checkbox", hint, all, none = "Nothing to choose from yet." } = {}) {
  const name = "c" + ++ids;
  const inputs = items.map(([value]) => h("input", { type, name, value, checked: chosen.includes(value) }));
  const box = h("fieldset", null, h("legend", null, all && items.length > 1 ? allBox(title, inputs) : title), hint && soft(hint), items.length ? items.map(([, text, small], i) =>
    h("label.choice", null, inputs[i], h("span", null, text, small && soft(small)))) : soft(none));
  return Object.defineProperties(box, { inputs: { value: inputs }, values: { get: () => inputs.filter(i => i.checked).map(i => i.value) } });
}

function allBox(title, inputs) {
  const box = h("input", { type: "checkbox", "aria-label": "All", title: "All or none" });
  const show = () => { const n = inputs.filter(i => i.checked).length; box.checked = n === inputs.length; box.indeterminate = n > 0 && !box.checked; };
  box.addEventListener("change", () => { for (const i of inputs) i.checked = box.checked; });
  for (const i of inputs) i.addEventListener("change", show);
  show();
  return h("label.choice", null, box, h("span", null, title));
}

/** Runs what a button does: one at a time, with any problem shown in the same place. */
async function act(control, box, work) {
  const error = box.querySelector(".error");
  error.textContent = "";
  control.disabled = true;
  try { await work(); } catch (e) { error.textContent = e.message; error.scrollIntoView({ block: "nearest" }); } finally { control.disabled = false; }
}

/** A form in the middle of the page. extra: buttons at the left. */
function form(title, body, { save = "Save", back, onsave, extra = [] }) {
  const submit = h("button.primary", null, save);
  const f = h("form.panel", { onsubmit: e => { e.preventDefault(); act(submit, f, onsave); } },
    h("h2", null, title), body, h("p.error", { role: "alert" }), h(".buttons", null, extra, h("span.space"), link("Cancel", back), submit));
  return f;
}

function sure(title, text, yes, work) {
  const go = button(yes, () => act(go, $("ask"), async () => { await work(); $("ask").close(); }), "danger.filled");
  $("ask").replaceChildren(h("h2", { id: "ask-title" }, title), h("p", null, text), h("p.error", { role: "alert" }),
    h(".buttons", null, h("span.space"), button("Cancel", () => $("ask").close()), go));
  $("ask").showModal();
}

function copyable(title, text, hint) {
  const b = button("Copy", async () => { try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch { b.textContent = "Select it and copy"; } });
  return h(".field", null, h("p.name", null, title), h(".copy", null, h("code", null, text), b), hint && soft(hint));
}

function go(hash) { if (location.hash === hash) draw(); else location.hash = hash; }

/** Shows a key once. It's never in the address, so going back doesn't show it again. */
function showKey(made, back, hint) {
  visit++; clearTimeout(timer);
  $("main").replaceChildren(h(".panel", null, h("h2", null, made.name), state("The key is ready"),
    copyable("API key", made.key, "Copy it now. It isn't shown again, but you can replace it at any time."),
    made.url && copyable("Address", `${made.url}${made.model ? "?model=" + made.model : ""}`, "For programs that work with OpenAI's Realtime API"),
    hint && soft(hint), h(".buttons", null, h("span.space"), link("Done", back, "primary"))));
  $("main").focus();
}

// Overview

async function overview() {
  const [o, people] = await Promise.all([get("overview"), get("people")]);
  const { items: devices } = o.sessions.items.length ? await get("models") : { items: [] };
  const names = Object.fromEntries(devices.map(m => [m.id, m.name]));
  const waiting = people.items.filter(p => p.role === "pending"), stuck = people.items.filter(p => p.unconfirmed.length);
  const trouble = o.parts.flatMap(p => p.problem ? [row(p.name, [state(p.problem, "bad")])] : p.checks.filter(c => !c.ok).map(c => row(`${p.name}: ${c.name}`, [state(c.detail, "warn")])));
  return [bar("Overview", link("Add device", "#devices/new", "primary")),
    h(".cards", null, o.parts.map(p => h(".row", null, h(".text", null, h("p.title", null, p.name),
      state(p.problem ? "Doesn't answer" : p.ok ? "Working" : "Needs attention", p.problem ? "bad" : p.ok ? "good" : "warn"), p.checks.map(c => soft(`${c.name}: ${c.detail}`)))))),
    (waiting.length || trouble.length || stuck.length || o.import_problem) && section("Needs attention"),
    o.import_problem && row("Existing people", [state(o.import_problem, "warn")]),
    waiting.map(p => row(`${p.name} is waiting for approval`, [soft(p.email || "")], link("Review", "#people"))),
    trouble, stuck.map(p => row(p.name, [unconfirmed(p)], link("Open", "#people/" + p.id))),
    section("Connected now"), o.sessions.items.length ? o.sessions.items.map(s => row(s.device, [state(s.state === "idle" ? "Ready" : "In a conversation"),
      soft([names[s.model], s.turns && `${s.turns} turns`, `since ${moment(s.connected_at)}`].filter(Boolean).join(" · "))],
      button("End", () => sure(`End ${s.device}'s connection?`, "A device that keeps a connection ready, such as a room speaker, connects again by itself.", "End it", async () => { await api("DELETE", "sessions/" + s.id); draw(); }), "danger")))
      : empty("No device is connected."),
    soft("What people say is never shown or recorded here.")];
}

const unconfirmed = p => state(`${and(p.unconfirmed.map(u => u.name))} hasn't confirmed the last change yet. Trying again…`, "warn");

// Devices

const allowed = (tools, all) => tools.length === all.length ? "The assistant may do everything on it" : !tools.length ? "The assistant may do nothing on it"
  : "The assistant may " + and(tools.map(t => [TOOLS[t] || t].flat()[0].toLowerCase()));

function online(d) {
  const talks = d.session, acts = d.phone?.online;
  if (d.phone?.blocked) return state("Blocked", "bad");
  if (talks && talks.state !== "idle") return state("In a conversation");
  if (talks || acts) return state(["Online", (d.key?.certificate || d.phone?.certificate?.in_use) && "verified by its certificate"].filter(Boolean).join(" · "));
  const seen = [d.phone?.last_seen, d.key?.last_used].filter(Boolean).sort().at(-1);
  return state(seen ? `Last seen ${ago(seen)}` : "Never connected", "soft");
}

function deviceLines(d, all, names) {
  return [online(d), soft(d.phone ? ["Phone", d.phone.model, d.phone.app_version && `app ${d.phone.app_version}`].filter(Boolean).join(" · ") : d.kind === "phone" ? "Phone" : "Room speaker"),
    soft([d.key ? `Talks to ${and(d.key.models.map(m => names[m] || "another model"))}` : "Not set up for conversations",
      admin() && (d.owner ? `managed by ${d.owner_name || "someone who was deleted"}` : "belongs to the household")].filter(Boolean).join(" · ")),
    d.phone ? soft(allowed(d.phone.tools, all)) : d.kind === "phone" && soft("Phone actions aren't connected")];
}

async function devices() {
  const [d, m, a] = await Promise.all([get("devices"), get("models"), admin() ? get("assistants") : null]);
  const names = Object.fromEntries(m.items.map(x => [x.id, x.name])), phones = Object.fromEntries(d.items.filter(x => x.phone).map(x => [x.phone_id || x.id, x.name]));
  return [bar(admin() ? "Devices" : "My devices", link("Add device", "#devices/new", "primary")),
    d.items.length ? d.items.map(x => row(x.name, deviceLines(x, d.tools, names), link("Edit", "#devices/" + x.id))) : empty("No devices yet."),
    d.setups.length && section("Waiting to be set up"),
    d.setups.map(s => row(s.name, [soft(`The setup code works for ${Math.ceil(s.seconds_left / 60)} more minutes`)], link("Show code", "#setup/" + s.id))),
    a && [section("Agents that may use phones", link("Add agent", "#agents/new")), a.items.length ? a.items.map(x => row(x.name, [soft(x.phones.length
      ? `May use ${and(x.phones.map(p => phones[p] || "a phone"))}, while they talk to it` : "May use no phones"), soft(x.last_used ? `Last used ${ago(x.last_used)}` : "Never used")],
      link("Edit", "#agents/" + x.id))) : empty("No agent may use phones yet.")],
    h("p", null, h("a", { href: "#activity" }, "What assistants did on phones"))];
}

/** Fields that several forms share. */
async function people() { return (await get("people")).items.filter(p => ["user", "builder", "admin"].includes(p.role)); }
const ownerField = (list, owner) => field("Who manages it", owner || "", "They can change or remove it.", { options: [["", "The household (admins only)"], ...list.map(p => [p.id, p.name])] });
const toolChoices = (all, chosen) => choices("What the assistant may do on it", all.map(t => [t, ...[TOOLS[t] || t].flat()]), chosen, { all: true });
/** The first choice comes first, as it's used when the device asks for none. */
function modelChoices(models, chosen) {
  const box = choices("Models it may use", [...models].sort((a, b) => (chosen.indexOf(a.id) >>> 0) - (chosen.indexOf(b.id) >>> 0)).map(m => [m.id, m.name]), chosen, { none: "There's no model for this person yet." });
  return h(".field", null, box, box.inputs.length > 1 && soft("The top one is used if the device doesn't ask for another."));
}
const picked = box => box.querySelector("fieldset").values;

async function device(id, list = "devices") {
  const [d, m, who] = await Promise.all([get(list), get("models"), admin() ? people() : []]);
  const x = d.items.find(i => i.id === id), back = "#" + list;
  if (!x) return gone(back);
  const name = field("Name", x.name, null, { required: true, maxlength: 40 }), owner = admin() && ownerField(who, x.owner);
  const models = x.key && modelChoices(m.items, x.key.models), tools = x.phone && toolChoices(d.tools, x.phone.tools);
  const kind = admin() && x.key && !x.phone && field("What it is", x.kind, null, { options: [["speaker", "Room speaker"], ["phone", "Phone"], ["program", "Program"]] });
  const cert = x.key?.certificate || x.phone?.certificate?.serial && x.phone.certificate, name_ = `Reset ${x.name}'s certificate?`;
  return form(x.name, [list === "devices" && online(x), name, owner, kind, models, tools,
    cert && h("div", null, h("p.name", null, "Certificate"), state(x.phone?.certificate?.revoked ? "Revoked at the CA" : "It proves itself with a certificate", x.phone?.certificate?.revoked ? "bad" : "good"),
      soft(`CN ${cert.name}`), cert.serial && soft(`Serial ${cert.serial}`), x.phone?.certificate?.expires_at && soft(`Valid until ${day(x.phone.certificate.expires_at)}. It renews by itself.`)),
    h(".buttons", null, cert && button("Reset certificate", () => sure(name_, "Only if it can't connect because its certificate was lost, expired or revoked. Until it shows a new one, its key alone is enough.", "Reset it",
      async () => { await api("DELETE", `devices/${id}/certificate`); draw(); })),
      x.key && button("Make a new key", () => sure(`Make a new key for ${x.name}?`, "The current key stops working right away. You'll have to enter the new one on it.", "Make a new key",
        async () => { const made = await api("POST", `devices/${id}/key`); $("ask").close(); showKey(made, back); }))),
  ], { back, extra: button(list === "keys" ? "Delete key" : "Remove device", () => sure(`Remove ${x.name}?`, "It's disconnected right away. To use it again, you'd have to set it up again.", "Remove it",
    async () => { await api("DELETE", "devices/" + id); go(back); }), "danger"),
  onsave: async () => {
    await api("PATCH", "devices/" + id, { name: name.value, key_revision: x.key?.revision, phone_revision: x.phone?.revision,
      ...(owner && { owner: owner.value || null }), ...(kind && { kind: kind.value }), ...(models && { models: picked(models) }), ...(tools && { tools: tools.values }) });
    go(kind && kind.value === "program" ? "#keys" : back);
  } });
}

async function newDevice() {
  const [d, m, who, a] = await Promise.all([get("devices"), get("models"), admin() ? people() : [], admin() ? get("assistants") : { items: [] }]);
  const kind = choices("What is it?", [["phone", "Phone", "It scans one QR code"], ["speaker", "Room speaker", d.can_set_up ? "You enter a code on it" : "You enter its key on it"]], [d.can_set_up ? "phone" : "speaker"], { type: "radio" });
  const name = field("Name", "", null, { required: true, maxlength: 40, placeholder: "Mom's Pixel" }), owner = admin() && ownerField(who, "");
  const models = modelChoices(m.items, m.items.length === 1 ? [m.items[0].id] : []), tools = toolChoices(d.tools, d.tools);
  const agents = choices("Agents that may use it", a.items.map(x => [x.id, x.name]), a.items.length === 1 ? [a.items[0].id] : [], { hint: "Only while the phone is in a conversation with it." });
  const show = () => { tools.hidden = kind.values[0] !== "phone" || !d.tools.length; agents.hidden = tools.hidden || !a.items.length; };
  kind.addEventListener("change", show); show();
  return form("Add a device", [kind, name, owner, models, tools, agents], { save: "Continue", back: "#devices", onsave: async () => {
    const body = { name: name.value, models: picked(models), ...(owner && { owner: owner.value || null }) };
    const phone = kind.values[0] === "phone";
    if (phone || d.can_set_up) go("#setup/" + (await api("POST", "setups", phone ? { ...body, tools: tools.values, ...(admin() && { agents: agents.values }) } : { ...body, kind: "speaker" })).id);
    else showKey(await api("POST", "keys", { ...body, kind: "speaker" }), "#devices", "Enter both on the room speaker.");
  } });
}

async function setup(id) {
  const s = await get("setups/" + id);
  if (!s.used && !s.seconds_left) return gone("#devices");
  const speaker = s.kind === "speaker", minutes = Math.ceil(s.seconds_left / 60);
  return h(".panel", null, h("h2", null, `Set up ${s.name}`),
    !s.used && speaker && [h("p", null, "On a new speaker, the installer asks for these after a few minutes:"), h("div", null, h("p.name", null, "Setup code"), h("p", null, h("code.big", null, s.code)),
      h("p.name", null, "Console address"), h("p", null, h("code", null, s.server))),
      copyable("Already installed? Run this on it", `~/agent-voice-assistant/.venv/bin/voiceagent enroll ${s.server} ${s.code}`), soft(`The code works once, for ${minutes} more minutes.`)],
    !s.used && !speaker && [h("p", null, "On the phone, open Voice Assistant, then tap ", h("b", null, "Scan setup code"), "."), h("img.qr", { src: s.qr, alt: "Setup QR code" }),
      soft(`It sets up conversations and phone actions together. It works once, for ${Math.ceil(s.seconds_left / 60)} more minutes.`),
      h("div", null, h("p.name", null, "Can't scan it?"), soft("Type the server and code in the app instead:"), h("p", null, h("code", null, s.server)), h("p", null, h("code.big", null, s.code)))],
    s.used && h(".box", { role: "status" }, state(s.talks ? "Conversations: connected" : "Conversations: ready for the first one", s.talks ? "good" : "soft"),
      s.phone_actions && state(s.acts ? "Phone actions: connected" : "Phone actions: waiting for the phone", s.acts ? "good" : "soft"),
      s.phone_actions && (s.agents.length ? state(s.agents_ready ? `${and(s.agents)} may use it` : `${and(s.agents)} may use it once it's connected`, s.agents_ready ? "good" : "soft")
        : soft(admin() ? "No agent may use it yet. You can allow one under Devices." : "An admin chooses which agent may use it."))),
    s.used && soft("Is this the wrong device? Remove it under Devices right away."),
    h("p.error", { role: "alert" }), h(".buttons", null, !s.used && button("Cancel this code", async e => { const b = e.target; act(b, b.closest(".panel"), async () => { await api("DELETE", "setups/" + id); go("#devices"); }); }, "danger"),
      h("span.space"), link("Done", "#devices", "primary")));
}

async function agent(id) {
  const [a, d] = await Promise.all([get("assistants"), get("devices")]), x = a.items.find(i => i.id === id);
  if (id !== "new" && !x) return gone("#devices");
  const name = field("Name", x?.name, null, { required: true, maxlength: 40, placeholder: "Skylar" });
  const phones = choices("Phones it may use", d.items.filter(i => i.phone).map(i => [i.phone_id, i.name]), x?.phones || [], { hint: "Only while the phone is in a conversation with it." });
  const hint = "In Hermes, put it in this profile's .env as DEVICE_TOOLS_KEY, then restart the gateway.";
  return form(x ? x.name : "Let an agent use phones", [name, phones, x && h(".buttons", null, button("Make a new key", () => sure(`Make a new key for ${x.name}?`, "The current key stops working right away.", "Make a new key",
    async () => { const made = await api("POST", `assistants/${id}/key`); $("ask").close(); showKey(made, "#devices", hint); })))], { back: "#devices", save: x ? "Save" : "Make key",
    extra: x ? button("Remove", () => sure(`Remove ${x.name}?`, "Its key stops working right away, so it can't use any phone.", "Remove it", async () => { await api("DELETE", "assistants/" + id); go("#devices"); }), "danger") : [],
    onsave: async () => {
      if (x) { await api("PATCH", "assistants/" + id, { revision: x.revision, name: name.value, phones: phones.values }); go("#devices"); }
      else showKey(await api("POST", "assistants", { name: name.value, phones: phones.values }), "#devices", hint);
    } });
}

async function activity() {
  const list = h(".field"), more = button("Show earlier", () => load()), error = h("p.error", { role: "alert" });
  let before = "";
  async function load() {
    const a = await get("activity" + (before && "?before=" + encodeURIComponent(before)));
    list.append(...a.items.map(c => row(DONE[c.tool] || c.tool, [soft([`${c.assistant_name || "An assistant"} on ${c.phone_name || "a phone"}`, moment(c.at)].join(" · "))],
      state(OUTCOMES[c.outcome] || c.outcome, c.outcome === "ok" ? "good" : ["phone_error", "abandoned"].includes(c.outcome) ? "soft" : "bad"))));
    before = a.items.at(-1)?.at;
    more.hidden = !a.more;
    if (!list.children.length) list.append(empty("Nothing yet."));
  }
  await load();
  return [bar("What assistants did on phones", link("Back", "#devices")), soft("The last 90 days. Contacts, numbers, messages and places are never recorded."), list, error, more];
}

// Models: realtime and backend

async function tested(control, box, path, body) {
  const old = box.querySelector(".box.result"), result = h(".box.result", { role: "status" }, state("Testing…", "soft"));
  if (old) old.replaceWith(result); else box.append(result);
  control.disabled = true;
  try {
    const t = await api("POST", path, body || {}, 100000);
    const line = (name, r) => state(`${name}: ${r.ok ? "answered" : "didn't work"} · ${(r.ms / 1000).toFixed(1)} s`, r.ok ? "good" : "bad");
    result.replaceChildren(...("llm" in t ? [["Agent", t.llm], ["Speech to text", t.stt], ["Text to speech", t.tts]] : [["Test", t]]).flatMap(([n, r]) => [line(n, r), !r.ok && soft(explain(r.detail))].filter(Boolean)));
  } catch (e) { result.replaceChildren(state(e.message, "bad")); } finally { control.disabled = false; }
}

function explain(detail) {
  if (/\b401\b|\b403\b/.test(detail)) return "It refused the saved key. If the key was changed at the service, enter the new one under Backend.";
  return detail.split("\n")[0].slice(0, 300);
}

const testButton = path => { const b = button("Test", () => tested(b, b.closest(".row, .panel").querySelector(".text") || b.closest(".panel"), path)); return b; };
const forWhom = (access, names) => access === "everyone" ? "for everyone" : access.length ? `for ${and(access.map(p => names[p] || "someone"))}` : "only for admins";

async function models() {
  const [m, p] = await Promise.all([get("models"), admin() ? get("people") : { items: [] }]), names = Object.fromEntries(p.items.map(x => [x.id, x.name]));
  const mine = m.items.filter(x => x.mine), shared = m.items.filter(x => !x.mine);
  return [bar(admin() ? "Realtime models" : "My realtime models", link("Add model", "#models/new", "primary")),
    h("p.soft", null, "What devices and programs connect to. Each one combines services from ", h("a", { href: "#backend" }, "Backend"), ": an agent, speech to text and text to speech."),
    mine.length ? mine.map(x => row(x.name, [soft(`Agent: ${x.services.llm} · Hears with: ${x.services.stt} · Speaks with: ${x.services.tts}, voice ${x.voice}`),
      soft([x.used_by.length ? `Used by ${and(x.used_by)}` : "Not used yet", admin() && (x.owner ? `made by ${x.owner_name || "someone who was deleted"}` : forWhom(x.access, names))].filter(Boolean).join(" · ")),
      soft(`Certificates: ${{ off: "not used", optional: "used when a device has one", required: "required" }[x.certificates]}`)], testButton(`models/${x.id}/test`), link("Edit", "#models/" + x.id))) : empty("No models yet."),
    shared.length && section("Shared with you"), shared.map(x => row(x.name, [soft("You can use it on your devices, but not change it")]))];
}

async function model(id) {
  const [m, s, v, who] = await Promise.all([get("models"), get("services"), get("voices"), admin() ? people() : []]), x = m.items.find(i => i.id === id && i.mine);
  if (id !== "new" && !x) return gone("#models");
  const missing = SERVICE_KINDS.filter(([r]) => !s.items.some(i => i.role === r));
  if (missing.length) return h(".panel", null, h("h2", null, "Add a model"), h("p", null, `First add ${and(missing.map(([, n]) => n.replace("Agents", "an agent").replace(/^S|^T/, c => c.toLowerCase())))} under Backend.`), h(".buttons", null, link("Go to Backend", "#backend", "primary")));
  const pick = (r, label) => field(label, x?.[r] || s.items.find(i => i.role === r).id, null, { options: s.items.filter(i => i.role === r).map(i => [i.id, i.name]) });
  const name = field("Name", x?.name, "Letters, digits, dots and dashes. Devices and programs send this name, so if you change it, change it on those that name it too.", { required: true, maxlength: 64, pattern: "[A-Za-z0-9][A-Za-z0-9._\\-]*" });
  const llm = pick("llm", "Agent (LLM)"), stt = pick("stt", "Speech to text"), tts = pick("tts", "Text to speech");
  const voice = field("Voice", x?.voice, "The name or ID the text-to-speech service uses for it", { required: true });
  const memory = soft("A Hermes profile has one memory. Everyone who uses this model shares it.");
  const note = () => { memory.hidden = s.items.find(i => i.id === llm.value)?.type !== "hermes"; };
  llm.addEventListener("change", note); note();
  const access = admin() && !x?.owner && field("Who may use it", !x || !x.access.length ? "none" : x.access === "everyone" ? "everyone" : "some", null, { options: [["everyone", "Everyone who is approved"], ["some", "People I choose"], ["none", "Only admins"]] });
  const chosen = access && choices("People", who.filter(p => p.role !== "admin").map(p => [p.id, p.name]), Array.isArray(x?.access) ? x.access : [], { hint: "Admins always may.", none: "Everyone here is an admin." });
  if (access) { const show = () => { chosen.hidden = access.value !== "some"; }; access.addEventListener("change", show); show(); }
  const said = x?.speakers || [], voices = v.items.map(i => [i.id, i.name || "Not named yet"]);
  const speakers = v.available && field("Whose names the agent may be told", said === "all" ? "all" : said.length ? "some" : "none", null, { options: [["none", "Nobody's"], ["some", admin() ? "Voices I choose" : "My own"], ...(admin() || said === "all" ? [["all", "Everyone it recognizes"]] : [])] });
  const heard = speakers && choices("Voices", voices, said === "all" ? [] : v.items.filter(i => said.includes(i.id) || said.includes(i.name)).map(i => i.id), { none: "No voices yet." });
  if (speakers) { const show = () => { heard.hidden = speakers.value !== "some"; }; speakers.addEventListener("change", show); show(); }
  const certificates = field("Device certificates", x?.certificates || "off", "\"Required\" keeps out devices without one.", { options: [["off", "Not used"], ["optional", "Used when a device has one"], ["required", "Required"]] });
  const f = form(x ? x.name : "Add a model", [name, llm, memory, stt, tts, voice, access, chosen, speakers, heard, certificates], { back: "#models", save: x ? "Save" : "Add model",
    extra: x ? [button("Delete", () => sure(`Delete ${x.name}?`, "This can't be undone.", "Delete it", async () => { await api("DELETE", "models/" + id); go("#models"); }), "danger"), testButton(`models/${id}/test`)] : [],
    onsave: async () => {
      const body = { name: name.value, llm: llm.value, stt: stt.value, tts: tts.value, voice: voice.value, certificates: certificates.value,
        ...(speakers && { speakers: speakers.value === "all" ? "all" : speakers.value === "some" ? heard.values : [] }),
        ...(access && { access: { everyone: "everyone", some: chosen.values, none: [] }[access.value] }) };
      if (speakers && speakers.value === said) delete body.speakers;
      await (x ? api("PATCH", "models/" + id, { ...body, revision: x.revision }) : api("POST", "models", body));
      go("#models");
    } });
  return f;
}

const host = url => { try { return new URL(url).host; } catch { return url; } };

async function backend() {
  const [s, p] = await Promise.all([get("services"), admin() ? get("people") : { items: [] }]), names = Object.fromEntries(p.items.map(x => [x.id, x.name]));
  const mine = s.items.filter(x => x.mine), shared = s.items.filter(x => !x.mine);
  return [bar(admin() ? "Backend services" : "My backend services"),
    soft(admin() ? "The services that realtime models are built from. Saved keys can be replaced, never shown." : "Bring your own agent, speech to text or text to speech, or build with the shared ones below."),
    !s.can_add && soft("Adding your own isn't possible yet: s2s has to be updated first."),
    SERVICE_KINDS.map(([role, title, add]) => [section(title, s.can_add && link(add, `#backend/new-${role}`)), mine.filter(x => x.role === role).map(x => row(x.name, [
      soft([host(x.url), x.has_api_key ? "key saved" : "no key", x.used_by.length ? `used by ${and(x.used_by)}` : "not used yet"].join(" · ")),
      admin() && soft(x.owner ? `${x.owner_name || "Someone"}'s own · only for their models` : x.access.length ? `${and(x.access.map(i => names[i] || "Someone"))} may build with it` : "Only admins build with it")],
      testButton(`services/${x.id}/test`), link("Edit", "#backend/" + x.id))), !mine.some(x => x.role === role) && empty("None yet.")]),
    shared.length && section("Shared with you"), shared.map(x => row(x.name, [soft(SERVICE_KINDS.find(k => k[0] === x.role)[1])]))];
}

async function service(id) {
  const [s, who] = await Promise.all([get("services"), admin() ? people() : []]), x = s.items.find(i => i.id === id && i.mine), isNew = id.startsWith("new-");
  if (!isNew && !x) return gone("#backend");
  const role = isNew ? id.slice(4) : x.role, body = h(".fields"), kinds = TYPES[role];
  if (!kinds) return gone("#backend");
  const type = isNew && kinds.length > 1 && field("Kind", kinds[0][0], null, { options: kinds });
  const name = field("Name", x?.name, "Letters, digits, dots and dashes", { required: true, maxlength: 64, pattern: "[A-Za-z0-9][A-Za-z0-9._\\-]*" });
  const outside = admin() ? "" : " It must be reachable from the internet; addresses on the home network are for admins.";
  const fields = {};
  const show = () => {
    const t = type ? type.value : x?.type || kinds[0][0], put = (key, ...rest) => (fields[key] = field(...rest));
    for (const k of Object.keys(fields)) delete fields[k];
    const list = [put("url", "Address", x?.url || { minimax: "wss://api.minimax.io/ws/v1/t2a_v2", elevenlabs: "https://api.elevenlabs.io" }[t], (x ? "If you change it, enter the key again." : t === "hermes" ? "For one profile, for example https://hermes.example.com/p/home/v1." : "") + outside, { required: true })];
    list.push(put("api_key", "API key", "", x?.has_api_key ? "Change it at the service first, then here. It works at once, without a restart." : null,
      { type: "password", autocomplete: "new-password", placeholder: x?.has_api_key ? "Saved. Enter a new one to replace it" : "" }));
    list.push(put("model", "Model at the service", x?.model || { hermes: "hermes-agent", "openai-stt": "whisper-1", "openai-tts": "tts-1", minimax: "speech-02-turbo", elevenlabs: "eleven_flash_v2_5" }[t], null, { required: true }));
    if (t === "openai-stt") list.push(put("language", "Language", x?.language || "en", "A code such as en or pt", { required: true }));
    if (t === "openai-tts") list.push(put("path", "Path", x?.path || "/v1/audio/speech", null, { required: true }));
    list.push(put("max_concurrent", "Requests at the same time", x?.max_concurrent ?? 0, "0 means no limit. Others wait their turn.", { type: "number", min: 0, required: true }));
    body.replaceChildren(...list);
  };
  if (type) type.addEventListener("change", show);
  show();
  const access = admin() && !x?.owner && choices("Who may build models with it", who.filter(p => p.role === "builder").map(p => [p.id, p.name]), x?.access || [], { hint: "Admins always may. Builders you choose:", none: "There are no builders yet." });
  return form(x ? x.name : SERVICE_KINDS.find(k => k[0] === role)[2], [x && soft(kinds.find(k => k[0] === x.type)?.[1] || x.type), type, name, body, access, x?.used_by.length && soft(`Used by ${and(x.used_by)}. To delete this service, choose another one there first.`)], {
    back: "#backend", save: x ? "Save" : "Add service",
    extra: x ? [button("Delete", () => sure(`Delete ${x.name}?`, "Its saved key is deleted too. This can't be undone.", "Delete it", async () => { await api("DELETE", "services/" + id); go("#backend"); }), "danger"), testButton(`services/${id}/test`)] : [],
    onsave: async () => {
      const data = { name: name.value, ...(access && { access: access.values }) };
      for (const [k, f] of Object.entries(fields)) if (k !== "api_key" && !(x && String(x[k]) === f.value)) data[k] = k === "max_concurrent" ? Number(f.value) : f.value.trim();
      if (fields.api_key.value) data.api_key = fields.api_key.value.trim();
      await (x ? api("PATCH", "services/" + id, { ...data, revision: x.revision }) : api("POST", "services", { ...data, type: type ? type.value : kinds[0][0] }));
      go("#backend");
    } });
}

// Speakers: the voices it recognizes

/** Records from the microphone and returns a WAV file. */
class Recorder {
  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    this.context = new AudioContext();
    this.source = this.context.createMediaStreamSource(this.stream);
    this.node = this.context.createScriptProcessor(4096, 1, 1);
    this.parts = [];
    this.node.onaudioprocess = e => this.parts.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    this.source.connect(this.node); this.node.connect(this.context.destination);
  }
  stop() {
    this.node.disconnect(); this.source.disconnect();
    this.stream.getTracks().forEach(t => t.stop());
    const rate = this.context.sampleRate, count = this.parts.reduce((n, p) => n + p.length, 0), view = new DataView(new ArrayBuffer(44 + count * 2));
    this.context.close();
    const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
    text(0, "RIFF"); view.setUint32(4, 36 + count * 2, true); text(8, "WAVEfmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, count * 2, true);
    let at = 44;
    for (const p of this.parts) for (const x of p) { view.setInt16(at, Math.max(-1, Math.min(1, x)) * 32767, true); at += 2; }
    return new Blob([view], { type: "audio/wav" });
  }
}

let recording = null;  // stopped when the page changes

/** A button that records, then sends. */
function recordButton(text, box, send) {
  const b = button(text, () => act(b, box, async () => {
    if (!recording) {
      const r = new Recorder();
      try { await r.start(); } catch { throw new Error("The microphone can't be used. Allow it for this page, then try again."); }
      recording = r; b.textContent = "Stop";
      return;
    }
    const sound = recording.stop();
    recording = null; b.textContent = text;
    await send(sound);
  }), "primary");
  return b;
}

const recorded = v => v.samples >= 10 ? state(`Recognized well · ${v.samples} recordings`) : state(v.samples ? `Needs more recordings · ${v.samples} so far` : "No recordings yet", "warn");

/** Records sentences for a voice, one after the other. Only this part changes, so that a form next to it keeps what was typed. */
function recorder(x) {
  const count = h("div"), sentence = h("p.sentence"), error = h("p.error", { role: "alert" });
  const show = () => { count.replaceChildren(recorded(x), soft("With 10 or more, assistants tell voices apart better.")); sentence.textContent = SENTENCES[x.samples % SENTENCES.length]; };
  const box = h(".panel", null, h("p.name", null, "Read this aloud"), sentence, soft("Speak as you normally would to the assistant."), count, error);
  box.append(h(".buttons", null, recordButton("Record", box, async sound => { x.samples = (await api("POST", `voices/${x.id}/samples`, sound, 70000)).samples; show(); })));
  show();
  return box;
}

async function voices() {
  const v = await get("voices");
  if (!v.available) return [bar("Speakers"), empty("Voice recognition isn't connected.")];
  const box = h(".field"), result = h("p", { role: "status" });
  const attempt = recordButton("Who is this?", box, async sound => {
    result.textContent = "Listening…";
    try { const t = await api("POST", "voices/test", sound, 70000); result.textContent = t.name && t.decision === "known" ? `That's ${t.name}.` : t.name ? `Not sure. Perhaps ${t.name}.` : "It doesn't know this voice."; }
    catch (e) { result.textContent = ""; throw e; }
  });
  attempt.className = "";
  box.append(result, h("p.error", { role: "alert" }));
  return [bar("Speakers", attempt, link("Invite someone", "#invite"), link("Add speaker", "#voices/new", "primary")),
    soft("People whose voice is recognized, so that agents know who is speaking. Add someone who is with you, or invite them. People with an account can also do it themselves, under My voice."), box,
    v.items.length ? v.items.map(x => row(x.name || "Not named yet", [x.blocked ? state("Blocked", "bad") : recorded(x), soft([x.language, agreed(x), x.owner_name && `linked to ${x.owner_name}`].filter(Boolean).join(" · "))], link("Edit", "#voices/" + x.id))) : empty("No speakers yet."),
    v.invites.length && section("Invited"), v.invites.map(i => row(i.name || i.email || "Someone", [soft(`Works until ${moment(i.expires_at)}`)],
      button("Cancel invitation", () => sure("Cancel this invitation?", "Its link stops working.", "Cancel it", async () => { await api("DELETE", "invites/" + i.id); draw(); }), "danger")))];
}

const agreed = x => x.consent ? `agreed on ${day(x.consent.at)}${x.enrolled_by ? `, in person with ${x.enrolled_by}` : ""}` : "hasn't agreed yet";

/** For someone who is there, so they can agree and record on this screen. */
function newVoice() {
  const name = field("Name", "", "What agents are told", { required: true, maxlength: 64 });
  const agree = choices("Their agreement", [["yes", "I agree that enCadence stores my voiceprint to recognize me", "For the person to tick themselves. An admin can delete it at any time. It isn't used for anything else."]], []);
  return form("Add a speaker", [soft("For someone who is with you now. They agree and record here, and need no account. If they aren't here, invite them instead."), name, agree], { save: "Continue", back: "#voices",
    onsave: async () => go("#voices/" + (await api("POST", "voices", { name: name.value, agree: agree.values.length === 1, in_person: true })).id) });
}

async function voice(id) {
  const [v, who] = await Promise.all([get("voices"), people()]), x = v.items.find(i => i.id === id);
  if (!x) return gone("#voices");
  const name = field("Name", x.name, "What agents are told", { required: true, maxlength: 64 });
  const stopped = x.owner && !who.some(p => p.id === x.owner);  // no access at the moment, so not in the list
  const taken = new Set(v.items.filter(i => i !== x).map(i => i.owner));
  const owner = field("Their account", x.owner || "", "They can then record more and delete it under My voice, and nobody else can add recordings.", { disabled: stopped, options: [["", stopped ? x.owner_name || "Someone without access" : "None"], ...who.filter(p => !taken.has(p.id)).map(p => [p.id, p.name])] });
  const open = x.can_record && x.consent, settings = form(x.name || "Speaker", [!open && recorded(x), soft(agreed(x).replace(/^./, c => c.toUpperCase())),
    !x.consent && soft("They can agree and record through their invitation."), x.owner && !x.can_record && soft("Only they can add recordings, under My voice."), name, owner], { back: "#voices",
    extra: button("Delete speaker", () => sure(`Delete ${x.name}'s voice?`, "All its recordings are deleted too. This can't be undone.", "Delete it", async () => { await api("DELETE", "voices/" + id); go("#voices"); }), "danger"),
    onsave: async () => { await api("PATCH", "voices/" + id, { revision: x.revision, name: name.value, ...(owner.value !== (x.owner || "") && !stopped && { owner: owner.value || null }) }); go("#voices"); } });
  return [open && recorder(x), settings];
}

async function invite() {
  const name = field("Name", "", "What agents are told", { required: true, maxlength: 64 }), email = field("Email address", "", "Leave it empty to get a link that you pass on yourself.", { type: "email" });
  return form("Invite someone", [soft("For someone who isn't with you. They agree and record on their own page."), name, email], { save: "Invite", back: "#voices", onsave: async () => {
    const made = await api("POST", "invites", { name: name.value, ...(email.value && { email: email.value }) }, 50000);
    if (made.email_sent) return go("#voices");
    visit++;
    $("main").replaceChildren(h(".panel", null, h("h2", null, `Invitation for ${made.name}`), copyable("Link", made.link, `Only for ${made.name}. It works until ${moment(made.expires_at)}.`), h(".buttons", null, h("span.space"), link("Done", "#voices", "primary"))));
  } });
}

async function myVoice() {
  const v = await get("voices"), x = v.items.find(i => i.mine);
  if (!v.available) return [bar("My voice"), empty("Voice recognition isn't connected.")];
  if (!v.can_record) return [bar("My voice"), empty("Sign in with your own account to record your voice.")];
  if (!x) {
    const name = field("Your name", me.name, "What agents are told", { required: true, maxlength: 64 });
    const agree = choices("Your agreement", [["yes", "I agree that enCadence stores my voiceprint to recognize me", "You can delete it here at any time. It isn't used for anything else."]], []);
    return form("My voice", [soft("With your voice recorded, assistants can tell who is speaking."), name, agree], { save: "Continue", back: "#devices", onsave: async () => { await api("POST", "voices", { name: name.value, agree: agree.values.length === 1 }); draw(); } });
  }
  return [bar("My voice"), row(x.name, soft(agreed(x).replace(/^./, c => c.toUpperCase())),
    button("Delete my voice", () => sure("Delete your voice?", "All your recordings are deleted too. Assistants no longer recognize you.", "Delete it", async () => { await api("DELETE", "voices/" + x.id); draw(); }), "danger")), recorder(x)];
}

// API keys for programs

async function keys() {
  const [k, m] = await Promise.all([get("keys"), get("models")]), names = Object.fromEntries(m.items.map(x => [x.id, x.name]));
  return [bar("API keys", link("Add API key", "#keys/new", "primary")), h("p.soft", null, "For programs that aren't a phone or a room speaker, such as a phone system. Devices get their keys under ", h("a", { href: "#devices" }, "Devices"), "."),
    k.items.length ? k.items.map(x => row(x.name, [x.session ? state("Connected now") : state(x.key.last_used ? `Last used ${ago(x.key.last_used)}` : "Never used", "soft"),
      soft([`May use ${and(x.key.models.map(i => names[i] || "another model"))}`, admin() && (x.owner ? `managed by ${x.owner_name}` : "managed by admins")].filter(Boolean).join(" · "))], link("Edit", "#keys/" + x.id))) : empty("No API keys yet.")];
}

async function newKey() {
  const [m, who] = await Promise.all([get("models"), admin() ? people() : []]);
  const name = field("What is it for?", "", null, { required: true, maxlength: 64, placeholder: "Front desk phone system" }), owner = admin() && ownerField(who.filter(p => p.role !== "user"), ""), models = modelChoices(m.items, []);
  return form("Add an API key", [name, owner, models], { save: "Make key", back: "#keys", onsave: async () =>
    showKey(await api("POST", "keys", { kind: "program", name: name.value, models: picked(models), ...(owner && { owner: owner.value || null }) }), "#keys") });
}

// People

const ROLES = { user: "User", builder: "Builder", admin: "Admin" };

async function everyone() {
  const p = await get("people"), [m, s, d] = await Promise.all([get("models"), get("services"), get("devices")]);
  const of = (list, id) => list.items.filter(x => x.owner === id).length, some = (n, word) => n && `${n} ${word}${n === 1 ? "" : "s"}`;
  const pending = p.items.filter(x => x.role === "pending"), ok = p.items.filter(x => ROLES[x.role]), none = p.items.filter(x => ["blocked", "leaving"].includes(x.role));
  const answer = (x, role) => { const b = button(role === "user" ? "Approve" : "Don't allow", () => act(b, b.closest("main"), async () => { await api("PUT", "people/" + x.id, { role }); role === "user" ? go("#people/" + x.id) : draw(); }), role === "user" ? "primary" : "danger"); return b; };
  return [bar("People"), h("p.error", { role: "alert" }), pending.length && section("Waiting for approval"), pending.map(x => row(x.name, [soft(x.email || "")], answer(x, "blocked"), answer(x, "user"))),
    ok.length && section("Approved"), ok.map(x => row(x.name, [soft([ROLES[x.role], some(of(d, x.id), "device"), some(of(m, x.id), "own model"), some(of(s, x.id), "own service")].filter(Boolean).join(" · ")), soft(x.email || ""), x.unconfirmed.length && unconfirmed(x)],
      x.id === p.me ? soft("You") : link("Edit", "#people/" + x.id))),
    none.length && section("No access"), none.map(x => row(x.name, [x.role === "leaving" ? state("Being deleted", "warn") : soft("Everything they own is stopped"), soft(x.email || ""), x.unconfirmed.length && unconfirmed(x)], x.role === "blocked" && link("Edit", "#people/" + x.id))),
    !p.items.length && empty("Nobody has signed in yet."), soft("People appear here after they first sign in.")];
}

async function person(id) {
  const [p, m, s] = await Promise.all([get("people"), get("models"), get("services")]), x = p.items.find(i => i.id === id);
  if (!x || x.role === "leaving") return gone("#people");
  const role = choices("Role", [["user", "User", "Uses the models you give them, and manages their own devices and voice"], ["builder", "Builder", "Also makes their own models and API keys, from their own services and the shared ones you choose below"],
    ["admin", "Admin", "Manages everything and everyone"], ["blocked", "No access", "Their devices, keys and voice stop working until you give access back"]], [x.role], { type: "radio" });
  const models = choices("Models they may use", m.items.filter(i => i.owner !== id && i.access !== "everyone").map(i => [i.id, i.name]), x.access, { hint: (n => n.length ? `Everyone may use ${and(n)}.` : null)(m.items.filter(i => i.access === "everyone").map(i => i.name)), none: "There are no other models." });
  const services = choices("Shared services they may build with", s.items.filter(i => i.owner !== id).map(i => [i.id, i.name, SERVICE_KINDS.find(k => k[0] === i.role)[1] + (i.type === "hermes" ? ". Its memory would be shared with them" : "")]), x.access, { hint: "Only these show up when they make a model.", none: "There are no services yet." });
  const show = () => { models.hidden = !["user", "builder"].includes(role.values[0]); services.hidden = role.values[0] !== "builder"; };
  role.addEventListener("change", show); show();
  return form(x.name, [soft([x.email, x.last_sign_in && `last signed in on ${day(x.last_sign_in * 1000)}`].filter(Boolean).join(" · ")), x.unconfirmed.length && unconfirmed(x), role, models, services], { back: "#people",
    extra: button("Delete person", () => sure(`Delete ${x.name}?`, "Their devices, keys, models and voice are deleted everywhere. This can't be undone.", "Delete them", async () => { await api("DELETE", "people/" + id); go("#people"); }), "danger"),
    onsave: async () => {
      const chosen = role.values[0];
      if (!chosen) throw new Error("Choose a role.");
      await api("PUT", "people/" + id, { role: chosen, ...(chosen !== "blocked" && { access: [...models.values, ...services.values] }) });
      go("#people");
    } });
}

// Moving around

const gone = back => h(".panel", null, h("h2", null, "Not found"), h("p", null, "It was removed, or the code has expired."), h(".buttons", null, link("Back", back, "primary")));

const LIVE = new Set(["overview", "devices", "setup", "keys"]);  // redrawn when something changed
const PAGES = {
  overview: () => overview(), devices: id => id === "new" ? newDevice() : id ? device(id) : devices(), setup, agents: agent, activity, models: id => id ? model(id) : models(),
  backend: id => id ? service(id) : backend(), voices: id => id === "new" ? newVoice() : id ? voice(id) : voices(), invite, voice: myVoice, keys: id => id === "new" ? newKey() : id ? device(id, "keys") : keys(), people: id => id ? person(id) : everyone(),
};
const TITLES = { overview: "Overview", devices: "Devices", setup: "Set up a device", agents: "Agent", activity: "Activity", models: "Realtime models", backend: "Backend", voices: "Speakers", invite: "Invite", voice: "My voice", keys: "API keys", people: "People" };
const ADMIN_ONLY = new Set(["overview", "agents", "voices", "invite", "people"]), BUILDERS = new Set(["models", "backend", "keys"]);

function menu(page) {
  const current = { setup: "devices", agents: "devices", activity: "devices", invite: "voices" }[page] || page;
  const item = (id, text, ...more) => h("a", { href: "#" + id, "aria-current": id === current && "page" }, text, more);
  const open = modelsOpen || ["models", "backend", "voices"].includes(current);
  const group = builds() && h(".group", null, h("button", { type: "button", "aria-expanded": String(open), onclick: () => { modelsOpen = !open; menu(page); } }, "Models ", h("span", { "aria-hidden": "true" }, open ? "▾" : "▸")),
    open && h(".sub", null, item("models", "Realtime"), item("backend", "Backend"), admin() && item("voices", "Speakers")));
  $("nav").replaceChildren(...[admin() && item("overview", "Overview"), item("devices", admin() ? "Devices" : "My devices"), group, builds() && item("keys", "API keys"),
    admin() && item("people", "People", asking ? h("span.count", { "aria-label": `${asking} waiting for approval` }, asking) : null), item("voice", "My voice")].filter(Boolean));
}

async function draw(again = false) {
  clearTimeout(timer);
  const mine = ++visit;
  if (recording) { recording.stop(); recording = null; }
  let [page, id] = location.hash.slice(1).split("/");
  if (!PAGES[page] || (ADMIN_ONLY.has(page) && !admin()) || (BUILDERS.has(page) && !builds())) [page, id] = [admin() ? "overview" : "devices"];
  let content;
  try {
    if (admin() && (page === "overview" || page === "people" || !again)) asking = (await get("people")).items.filter(p => p.role === "pending").length;
    content = await PAGES[page](id);
    $("offline").hidden = true;
  } catch (e) {
    if (mine !== visit || e.status === 401) return;
    $("offline").hidden = !e.offline;
    if (again === true) content = null;
    else content = h(".panel", null, h("p.error", null, e.message), h(".buttons", null, button("Try again", () => draw(), "primary")));
  }
  if (mine !== visit) return;  // another page was opened meanwhile
  if (content) {
    const next = h("div", null, content), look = next.innerHTML.replace(/(id|for|name|aria-describedby)="[fc]\d+h?"/g, "");
    menu(page);
    if (again !== true || look !== drawn) $("main").replaceChildren(...next.childNodes);
    drawn = look;
    if (again !== true) { document.title = `${TITLES[page]} · enCadence`; scrollTo(0, 0); $("main").focus({ preventScroll: true }); }
  }
  if (LIVE.has(page) && (!id || page === "setup")) timer = setTimeout(refresh, page === "setup" ? 2000 : POLL_MS);
}

/** Leaves the page alone while someone is reading a test result or answering a question. */
function refresh() {
  if (document.hidden || $("ask").open || document.querySelector(".result")) { timer = setTimeout(refresh, POLL_MS); return; }
  draw(true);
}

/** Shows what this visitor may see: the sign-in form, a wait for approval, or the console. */
async function start() {
  clearTimeout(timer); visit++;
  if ($("ask").open) $("ask").close();
  let s;
  try { s = await get("session"); } catch (e) {
    $("main").replaceChildren(h(".panel.narrow", null, h("h2", null, "enCadence"), h("p.error", { role: "alert" }, e.message)));
    timer = setTimeout(start, POLL_MS);
    return;
  }
  me = s;
  const inside = s.signed_in && !NOT_YET[s.role] && s.role !== "leaving";
  $("header").hidden = !inside;
  if (inside) { $("who").textContent = [s.name || "Admin password", s.name && ROLES[s.role]].filter(Boolean).join(" · "); return draw(); }
  const signOut = button("Sign out", leave);
  if (s.signed_in) {
    const [title, text] = NOT_YET[s.role] || NOT_YET.blocked;
    $("main").replaceChildren(h(".panel.narrow", null, h("h2", null, title), h("p", { role: "status" }, text), soft(`Signed in as ${s.name}`), signOut));
    timer = setTimeout(start, POLL_MS);
    return;
  }
  const problem = PROBLEMS[new URLSearchParams(location.search).get("problem")];
  if (location.search) history.replaceState(null, "", "/" + location.hash);
  const box = h(".panel.narrow", null, h("h2.brand", null, h("img", { src: "/mark.svg", alt: "" }), "enCadence"), problem && h("p", { role: "alert", class: "bad" }, problem), s.sso?.ready && h("a.button.primary", { href: "/sso/login" }, `Sign in with ${s.sso.name}`));
  if (s.password === "set") {
    const password = field("Admin password", "", null, { type: "password", autocomplete: "current-password", required: true }), b = h("button" + (s.sso?.ready ? "" : ".primary"), null, "Sign in");
    const f = h("form.field", { onsubmit: e => { e.preventDefault(); act(b, f, async () => { await api("POST", "session", { password: password.value }); start(); }); } },
      h("input", { type: "text", name: "username", value: "admin", autocomplete: "username", hidden: true }), password, h("p.error", { role: "alert" }), b);
    box.append(f);
  } else if (!s.sso?.ready) box.append(h("p", null, s.password === "unset" ? "No admin password has been set yet. Set one on the server, then reload this page:" : "Signing in is turned off. Set up single sign-on on the server."), s.password === "unset" && h("code", null, "python -m encadence set-admin-password") || "");
  $("main").replaceChildren(box);
}

async function leave() { try { await api("DELETE", "session"); } finally { location.hash = ""; start(); } }

$("sign-out").addEventListener("click", leave);
addEventListener("hashchange", () => { if (me.signed_in) draw(); });
start();
