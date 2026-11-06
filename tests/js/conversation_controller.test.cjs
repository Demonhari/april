const assert = require("node:assert/strict");
const Controller = require("../../apps/desktop/web/conversation_controller.js");

async function run() {
  let recording = false;
  let sent = [];
  let spoken = [];
  let ended = [];
  let timers = [];
  let now = 0;
  let recordCount = 0;
  let controller;
  controller = new Controller({
    native: {
      conversation_start: async () => ({ ok: true, input_ready: true, output_ready: true, speech_done_seq: 0 }),
      conversation_end: async (reason) => { ended.push(reason); return { ok: true }; },
    },
    onState: () => {}, onChatVisible: () => {},
    matchCommand: (text) => text === "bring up chat section" ? "show_chat" : text === "stop talking" ? "stop_speaking" : null,
    command: async (command) => { if (command === "stop_speaking") await controller.interrupt(); },
    record: async () => { recordCount += 1; recording = true; return { cancel: async () => { recording = false; } }; },
    transcribe: async (wav) => wav,
    send: async (text, origin) => { sent.push([text, origin]); return { ok: true, reply: "Short answer." }; },
    speak: async (text) => { assert.equal(recording, false); spoken.push(text); return spoken.length; },
    speakFixed: async (text) => { assert.equal(recording, false); spoken.push(text); return spoken.length; },
    stopSpeech: async () => {}, speechSequence: async () => spoken.length,
    waitSpeechDone: async () => {}, checkRoute: async () => true,
    delay: async () => {}, now: () => now,
    setTimer: (fn, ms) => { const t = { fn, ms }; timers.push(t); return t; },
    clearTimer: (t) => { timers = timers.filter((item) => item !== t); },
  });
  assert.equal(await controller.start({ enabled: true, consent: true, greetingAlreadyPlayed: true }), true);
  assert.equal(controller.state, "listening");
  assert.equal(recording, true);
  await controller._utterance("bring up chat section");
  assert.equal(sent.length, 0, "deterministic chat UI command never sends a turn");
  assert.equal(recording, true);
  assert.ok(timers.some((timer) => timer.ms === 1500), "route monitoring resumes after each utterance");
  recording = false;
  controller.recorder = null;
  await controller._utterance("what time is it");
  assert.deepEqual(sent, [["what time is it", "voice"]]);
  assert.equal(spoken[0], "Short answer.");
  assert.equal(recording, true, "capture resumes only after playback completion");
  const beforeStop = recordCount;
  await controller._utterance("stop talking");
  assert.equal(recordCount, beforeStop + 1, "stop command reopens exactly one recorder");
  assert.equal(await controller.end("goodbye"), undefined);
  assert.equal(recording, false);
  assert.deepEqual(ended, ["goodbye"]);

  const timers2 = [];
  const silent = new Controller({
    native: { conversation_start: async () => ({ ok: true, input_ready: true, output_ready: true }), conversation_end: async (r) => { ended.push(r); } },
    onState: () => {}, onChatVisible: () => {}, matchCommand: () => null, command: async () => {},
    record: async () => ({ cancel: async () => {} }), transcribe: async () => "",
    send: async () => ({ ok: true }), speak: async () => 0, speakFixed: async () => 0,
    stopSpeech: async () => {}, speechSequence: async () => 0, waitSpeechDone: async () => {},
    checkRoute: async () => true, delay: async () => {}, now: () => now,
    setTimer: (fn, ms) => { const t = { fn, ms }; timers2.push(t); return t; }, clearTimer: () => {},
  });
  await silent.start({ enabled: true, consent: true, timeout: 30, greetingAlreadyPlayed: true });
  const silence = timers2.find((timer) => timer.ms === 30000);
  now = 30000;
  await silence.fn();
  assert.equal(silent.state, "off");
}
run().then(() => console.log("conversation controller: ok"));
