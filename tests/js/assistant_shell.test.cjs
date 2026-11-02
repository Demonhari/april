"use strict";

// Behavioural tests for the DOM-free parts of the assistant shell: the store
// and orb derivation, SSE parsing and event mapping, Core-response
// normalisation, approval descriptions, the Markdown subset and WAV encoding.
const path = require("path");
const WEB = path.join(__dirname, "..", "..", "apps", "desktop", "web");
const S = require(path.join(WEB, "store.js"));
const E = require(path.join(WEB, "events.js"));
const U = require(path.join(WEB, "ui.js"));
const Core = require(path.join(WEB, "core_client.js"));
const V = require(path.join(WEB, "voice.js"));

let failures = 0;
function check(name, condition) {
  if (!condition) {
    failures += 1;
    console.error("FAIL: " + name);
  } else {
    console.log("ok: " + name);
  }
}

function run(actions, state) {
  return actions.reduce(function (s, a) { return S.reduce(s, a); }, state || S.initialState());
}

// --- features ----------------------------------------------------------------
const f = S.normalizeFeatures({ work: true, chat_origin: "yes", speech: { transcribe: true, speak: 1 }, rogue: true });
check("feature true kept", f.work === true);
check("non-boolean feature is false", f.chat_origin === false);
check("speech transcribe kept", f.speech.transcribe === true);
check("speech speak strict", f.speech.speak === false);
check("unknown feature dropped", !("rogue" in f));
check("missing features all false", Object.values(S.normalizeFeatures(null)).every(function (v) {
  return v === false || (typeof v === "object" && !v.transcribe && !v.speak);
}));

// --- orb derivation ----------------------------------------------------------
let st = run([{ type: "CONVERSATION_NEW", id: "c1" }]);
check("idle by default", S.deriveOrb(st).key === "idle" && S.deriveOrb(st).label === "Ready");
check("offline wins", S.deriveOrb(run([{ type: "ONLINE", online: false }, { type: "VOICE", patch: { mic: "listening" } }], st)).key === "offline");
check("listening", S.deriveOrb(run([{ type: "VOICE", patch: { mic: "listening" } }], st)).key === "listening");
check("transcribing", S.deriveOrb(run([{ type: "VOICE", patch: { mic: "transcribing" } }], st)).key === "transcribing");
check("speaking", S.deriveOrb(run([{ type: "VOICE", patch: { speaking: true } }], st)).key === "speaking");
check("thinking while streaming", S.deriveOrb(run([{ type: "STREAMING", streaming: true }], st)).key === "thinking");
check("waiting on approval", S.deriveOrb(run([{ type: "APPROVALS", list: [{ id: "a" }] }], st)).label === "Waiting for you");
check("attention on error", S.deriveOrb(run([{ type: "ERROR", error: { code: "x" } }], st)).key === "attention");
const working = run([{ type: "WORK", items: [{ id: "w1", state: "running" }, { id: "w2", state: "queued" }] }], st);
check("working label counts", S.deriveOrb(working).label === "Working on 2 tasks");
const failed = run([{ type: "WORK", items: [{ id: "w1", state: "failed" }] }], st);
check("failed work needs attention", S.deriveOrb(failed).key === "attention" && S.attentionCount(failed) === 1);
check("seen failed work clears badge", S.attentionCount(run([{ type: "ATTENTION_SEEN" }], failed)) === 0);

// --- timeline ------------------------------------------------------------------
st = run([
  { type: "TIMELINE_ADD", item: { id: "a1", kind: "message", role: "assistant", text: "", status: "streaming" } },
  { type: "MESSAGE_APPEND", id: "a1", text: "Hel" },
  { type: "MESSAGE_APPEND", id: "a1", text: "lo" },
  { type: "MESSAGE_FINAL_TEXT", id: "a1", text: "ignored because text exists" },
  { type: "MESSAGE_STATUS", id: "a1", status: "done" },
], st);
const a1 = st.conversation.timeline[0];
check("tokens append", a1.text === "Hello");
check("final text does not overwrite streamed text", a1.text === "Hello" && a1.status === "done");
st = run([{ type: "CARD_UPSERT", card: { id: "k1", kind: "error", code: "x" } }, { type: "CARD_UPSERT", card: { id: "k1", message: "m" } }], st);
check("card appended once", st.conversation.timeline.filter(function (i) { return i.cardId === "k1"; }).length === 1);
check("card merged", st.cards.k1.code === "x" && st.cards.k1.message === "m");
check("resolve unknown card is a no-op", run([{ type: "CARD_RESOLVE", id: "nope" }], st) === st);
const project = run([{ type: "ACTIVE_PROJECT", id: "p1" }, { type: "CONVERSATION_NEW", id: "c2" }]);
check("new conversation keeps active project", project.conversation.projectId === "p1");

// --- SSE parsing -------------------------------------------------------------
const parser = E.createSseParser();
const first = parser.push('event: token\ndata: {"request_id":"r","event":"token","payload":{"text":"Hi"}}\n\nevent: do');
const second = parser.push('ne\ndata: {"request_id":"r","event":"done","payload":{"finish_reason":"stop"}}\r\n\r\n');
check("frames split across chunks", first.length === 1 && second.length === 1 && second[0].event === "done");
check("bad frames ignored", E.parseFrame("data: {not json") === null);

// --- event mapping -------------------------------------------------------------
let out = E.eventToActions({ event: "token", payload: { text: "x" } }, { messageId: "m" });
check("token maps to append", out.actions[0].type === "MESSAGE_APPEND" && out.actions[0].text === "x");
out = E.eventToActions({ event: "approval_required", payload: { approval: { approval_id: "ap9", tool: "git_commit" } } }, { messageId: "m" });
check("approval_id normalised to id", out.actions[0].card.approval.id === "ap9" && out.actions[0].card.id === "approval-ap9");
check("approval triggers refresh", out.effects.some(function (e) { return e.what === "approvals"; }));
out = E.eventToActions({ event: "approval_required", payload: { approval: {} } }, { messageId: "m" });
check("approval without id makes no card", out.actions.length === 0);
out = E.eventToActions({ event: "meta", payload: { agent: "general_agent" } }, { messageId: "m" });
check("structural events stay out of the conversation", out.actions.length === 0 && out.effects.length === 0);
out = E.eventToActions({ event: "ui_open", payload: { target: "settings/usage" } }, { messageId: "m" });
check("ui_open becomes an effect", out.effects[0].type === "ui_open");
out = E.eventToActions({ event: "error", payload: { code: "connection_required", message: "no" } }, { messageId: "m" });
check("error makes a card and marks message", out.actions.some(function (a) { return a.type === "CARD_UPSERT" && a.card.kind === "error"; }) &&
  out.actions.some(function (a) { return a.type === "MESSAGE_STATUS" && a.status === "error"; }));
check("route settings", E.routeForTarget("settings/voice").sheet === "settings/voice");
check("route unknown settings ignored", E.routeForTarget("settings/secrets") === null);
check("route drawer", E.routeForTarget("drawer/inbox").drawer === "inbox");
check("route review", E.routeForTarget("review/abc").review === "abc");
check("route junk ignored", E.routeForTarget("javascript:alert(1)") === null);

// --- Core normalisation --------------------------------------------------------
check("error envelope", Core.errorFrom(409, { error: { code: "speech_not_configured", message: "m" } }).code === "speech_not_configured");
check("fastapi detail", Core.errorFrom(409, { detail: "pagination_out_of_bounds" }).code === "pagination_out_of_bounds");
check("network error", Core.errorFrom(0, null).code === "network");
const dev = Core.workFromDeveloperTask({ id: "d1", state: "pending_approval", digest: "dg", payload: { brief: "Fix login", source: { manifest: [1, 2], bytes: 10 } } });
check("developer pending becomes waiting with share", dev.state === "waiting_for_you" && dev.share.digest === "dg");
check("developer review exposes review id", Core.workFromDeveloperTask({ id: "d2", state: "review", payload: { brief: "x" } }).review_id === "d2");
const job = Core.workFromJob({ id: "j1", job_type: "repository_index", status: "failed", error_code: "lease_expired", progress_percent: 40 });
check("job failed has retry", job.state === "failed" && job.recovery[0].capability === "work.retry" && job.title === "Indexing project");
check("work sorted newest first", Core.sortWork([{ id: "a", updated_at: "2026-01-01" }, { id: "b", updated_at: "2026-02-01" }])[0].id === "b");
const fb = Core.connectionsFallback({ mode: "proposal-only" }, { claude: { available: true }, codex: { available: false, reason: "not signed in" } });
check("fallback never claims verified", fb.lanes.every(function (l) { return !l.verified_at; }) && fb.fallback === true);
check("fallback marks checked CLI", fb.lanes.find(function (l) { return l.id === "claude_code_cli"; }).state === "connected");
check("fallback chat lanes unknown", fb.lanes.find(function (l) { return l.id === "claude_api"; }).state === "unknown");

// --- approval descriptions -----------------------------------------------------
let d = U.describeApproval({ tool: "git_commit", args: { repo_path: "/Users/h/code/swico", message: "fix" }, permission_level: 3 });
check("commit title", d.title === "Commit changes in swico" && d.lines[0].indexOf("fix") >= 0 && d.risk === "Changes your code or files");
d = U.describeApproval({ tool: "run_command", args: { argv: ["pytest", "-q"], cwd: "/x/repo" }, permission_level: 3 });
check("command shows argv", d.lines[0] === "pytest -q");
d = U.describeApproval({ tool: "open_url", args: { url: "https://example.com" }, permission_level: 5 });
check("level 5 wording", d.risk === "Acts outside your Mac");
check("unknown tool humanised", U.describeApproval({ tool: "apply_magic", permission_level: 4 }).title === "Apply magic");

// --- markdown subset -----------------------------------------------------------
const md = U.parseMarkdown("# Title\n\nSome **bold** text\n\n- a\n- b\n\n```js\nlet x = 1;\n```\n1. one");
check("markdown blocks", md.map(function (b) { return b.type; }).join(",") === "heading,p,ul,code,ol");
check("code block keeps text", md[3].text === "let x = 1;");
const inline = U.parseInline("use `<script>` and **this**");
check("inline code stays text", inline[1].type === "code" && inline[1].text === "<script>");
check("inline strong", inline[3].type === "strong");

// --- WAV encoding --------------------------------------------------------------
const samples = new Float32Array(48000);
for (let i = 0; i < samples.length; i++) samples[i] = Math.sin(i / 10) * 0.5;
const wav = V.encodeWav(samples, 48000);
const view = new DataView(wav);
const tag = function (o) { return String.fromCharCode(view.getUint8(o), view.getUint8(o + 1), view.getUint8(o + 2), view.getUint8(o + 3)); };
check("RIFF/WAVE header", tag(0) === "RIFF" && tag(8) === "WAVE" && tag(36) === "data");
check("16 kHz mono 16-bit", view.getUint32(24, true) === 16000 && view.getUint16(22, true) === 1 && view.getUint16(34, true) === 16);
check("one second downsampled", view.getUint32(40, true) === 32000);
const long = V.encodeWav(new Float32Array(16000 * 60), 16000);
check("encoded audio capped at 1 MB", long.byteLength <= V.MAX_BYTES);

if (failures > 0) {
  console.error(failures + " assistant shell checks failed");
  process.exit(1);
}
console.log("all assistant shell checks passed");
