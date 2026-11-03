"use strict";

// Pure JavaScript behaviour check. A fake WebAudio source exercises silence and
// utterance handling; this never uses a microphone, provider or sound output.
const assert = require("node:assert/strict");
const path = require("node:path");
const voice = require(path.join(__dirname, "../../apps/desktop/web/voice.js"));

const stopped = [];
let node = null;
Object.defineProperty(globalThis, "navigator", { configurable: true, value: {
  mediaDevices: {
    async getUserMedia(options) {
      assert.equal(options.video, false);
      return { getTracks() { return [{ stop() { stopped.push(true); } }]; } };
    },
  },
} });
globalThis.AudioContext = class {
  constructor() { this.sampleRate = 48000; this.destination = {}; }
  async resume() {}
  async close() {}
  createMediaStreamSource() {
    return { connect() {}, disconnect() {} };
  }
  createScriptProcessor() {
    node = { connect() {}, disconnect() {}, onaudioprocess: null };
    return node;
  }
};

function sample(value) {
  const samples = new Float32Array(4096).fill(value);
  node.onaudioprocess({ inputBuffer: { getChannelData() { return samples; } } });
}

async function main() {
  let utterances = [];
  const first = await voice.startHandsFree({
    onUtterance(wav) { utterances.push(wav); },
  });
  for (let index = 0; index < 45; index++) sample(0);
  assert.deepEqual(utterances, [], "silence must never be submitted for transcription");
  await first.cancel();

  let finish;
  const completed = new Promise(resolve => { finish = resolve; });
  const second = await voice.startHandsFree({
    onUtterance(wav) { utterances.push(wav); finish(); },
  });
  for (let index = 0; index < 9; index++) sample(0.22);
  for (let index = 0; index < 14; index++) sample(0);
  await Promise.race([
    completed,
    new Promise((_resolve, reject) => setTimeout(
      () => reject(new Error("VAD failed to detect utterance")), 500
    )),
  ]);
  assert.equal(utterances.length, 1);
  const view = new DataView(utterances[0]);
  assert.equal(view.getUint32(24, true), 16000, "STT must get 16 kHz audio");
  assert(utterances[0].byteLength <= voice.MAX_BYTES);
  await second.cancel();
  assert.equal(stopped.length, 2, "audio tracks must close on silence/capture cleanup");
  console.log("APRIL AirPods hands-free silence/utterance gate: PASS");
}

main().catch(error => { console.error(error); process.exitCode = 1; });
