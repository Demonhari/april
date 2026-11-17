const assert = require("node:assert/strict");
require("../../apps/desktop/web/speech_stream.js");
const Controller = require("../../apps/desktop/web/conversation_controller.js");

function harness(responses, timeout = 30) {
  const sent = [], spoken = [], commands = [], ended = [], calls = [];
  let deliveryBegins = 0, deliveryEnds = 0;
  let now = 0;
  let pendingListen = null;
  const listeners = responses.slice();
  const fake = {
    native: {
      conversation_start: async () => ({ok: true, input_ready: true, output_ready: true, speech_done_seq: 0}),
      conversation_end: async reason => { ended.push(reason); return {ok: true}; },
    },
    onState: state => calls.push(state),
    onChatVisible: () => {},
    matchCommand: text => ({
      "bring up chat section": "show_chat", "hide chat": "hide_chat",
      "goodbye April": "end_conversation", "stop speaking": "stop_speaking",
    })[text] || null,
    command: async command => { commands.push(command); },
    listen: async () => {
      calls.push("listen");
      now += 15000;
      if (pendingListen) return pendingListen;
      const next = listeners.shift();
      if (!next) throw new Error("unexpected extra native dictation attempt");
      return next;
    },
    cancelListen: async () => { calls.push("cancel_listen"); },
    send: async (text, origin, onToken) => {
      sent.push([text, origin]);
      if (onToken) { onToken("Short answer."); onToken(" Follow-up."); }
      return {ok: true, reply: "Short answer. Follow-up."};
    },
    speak: async text => { spoken.push(text); return spoken.length; },
    beginReply: async () => { deliveryBegins += 1; return {ok: true, delivery_id: "1"}; },
    speakChunk: async text => { spoken.push(text); return spoken.length; },
    endReply: async () => { deliveryEnds += 1; },
    speakFixed: async text => { spoken.push(text); return spoken.length; },
    stopSpeech: async () => { calls.push("stop_speech"); },
    speechSequence: async () => spoken.length,
    waitSpeechDone: async () => true,
    checkRoute: async () => true,
    delay: async ms => { assert.equal(ms, 400); calls.push("speech_tail"); },
    now: () => now,
    setTimer: (_fn, _ms) => 1,
    clearTimer: () => {},
  };
  return {
    controller: new Controller(fake), calls, sent, spoken, commands, ended,
    deliveryCounts: () => [deliveryBegins, deliveryEnds],
    start: () => new Controller(fake).start({ enabled: true, consent: true, timeout, greetingAlreadyPlayed: true }),
    setPending: promise => { pendingListen = promise; },
  };
}

async function run() {
  const success = harness([
    {ok: true, text: "What is April working on?"},
    {ok: true, text: "bring up chat section"},
    {ok: true, text: "hide chat"},
    {ok: true, text: "goodbye April"},
  ]);
  await success.controller.start({enabled: true, consent: true, timeout: 30, greetingAlreadyPlayed: true});
  assert.deepEqual(success.sent, [["What is April working on?", "voice"]]);
  assert.deepEqual(success.commands, ["show_chat", "hide_chat", "end_conversation"]);
  assert.deepEqual(success.ended, ["goodbye"]);
  assert.equal(success.spoken[0], "Short answer.");
  assert.equal(success.controller.state, "off");
  assert.ok(success.calls.indexOf("speech_tail") < success.calls.indexOf("listen"));
  assert.equal(success.spoken[0], "Short answer.");
  assert.equal(success.spoken[1], "Follow-up.");
  assert.deepEqual(success.deliveryCounts(), [1, 1]);
  assert.ok(success.calls.indexOf("speaking") > success.calls.indexOf("thinking"));

  const silence = harness([{ok: false, reason: "no_speech"}, {ok: false, reason: "no_speech"}]);
  await silence.controller.start({enabled: true, consent: true, timeout: 30, greetingAlreadyPlayed: true});
  assert.deepEqual(silence.ended, ["silence_timeout"]);
  assert.deepEqual(silence.sent, []);

  const failure = harness([{ok: false, reason: "on_device_unavailable"}]);
  await failure.controller.start({enabled: true, consent: true, timeout: 30, greetingAlreadyPlayed: true});
  assert.deepEqual(failure.ended, ["stt_failure"]);
  assert.deepEqual(failure.spoken, ["I can't use on-device dictation right now. Check Settings, Voice."]);

  let firstResolve;
  const interrupted = harness([{ok: true, text: "goodbye April"}]);
  interrupted.setPending(new Promise(resolve => { firstResolve = resolve; }));
  const first = interrupted.controller.start({enabled: true, consent: true, greetingAlreadyPlayed: true});
  for (let i = 0; i < 30 && !interrupted.calls.includes("listen"); i++) await Promise.resolve();
  assert.ok(interrupted.calls.includes("listen"));
  interrupted.setPending(null);
  await interrupted.controller.interrupt();
  firstResolve({ok: true, text: "stale private audio"});
  await first;
  assert.ok(interrupted.calls.includes("cancel_listen"));
  assert.deepEqual(interrupted.ended, ["goodbye"]);
  assert.deepEqual(interrupted.sent, [], "stale dictation response must never send");

  console.log("conversation controller native dictation: ok");
}
run().catch(error => { console.error(error); process.exitCode = 1; });
