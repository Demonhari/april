"use strict";

// Push-to-talk capture and reply playback for the assistant shell.
//
// Recording happens only while the user holds the orb/mic or the shortcut,
// and always stops on release, after 30 seconds, at ~1 MB, or when the window
// loses focus or is hidden. Audio stays in memory and is sent once to Core's
// /voice/transcribe; nothing is written to storage. No local speech model is
// used anywhere: transcription and speech are Core's hosted providers.
(function (root) {
  const TARGET_RATE = 16000;
  const MAX_SECONDS = 30;
  const MAX_BYTES = 1000000;

  // Float32 mono samples at `rate` -> 16 kHz 16-bit PCM WAV (ArrayBuffer).
  function encodeWav(samples, rate) {
    const ratio = rate / TARGET_RATE;
    const maxFrames = Math.floor((MAX_BYTES - 44) / 2);
    const n = Math.min(Math.floor(samples.length / ratio), maxFrames);
    const out = new ArrayBuffer(44 + n * 2);
    const v = new DataView(out);
    const str = function (pos, s) { for (let i = 0; i < s.length; i++) v.setUint8(pos + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, TARGET_RATE, true); v.setUint32(28, TARGET_RATE * 2, true);
    v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, "data"); v.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.max(start + 1, Math.floor((i + 1) * ratio));
      let total = 0;
      let count = 0;
      for (let j = start; j < end && j < samples.length; j++) { total += samples[j]; count += 1; }
      const x = Math.max(-1, Math.min(1, count ? total / count : 0));
      v.setInt16(44 + i * 2, x < 0 ? x * 32768 : x * 32767, true);
    }
    return out;
  }

  function rms(block) {
    let sum = 0;
    for (let i = 0; i < block.length; i++) sum += block[i] * block[i];
    return Math.sqrt(sum / Math.max(1, block.length));
  }

  // Returns a recorder handle: { stop(): Promise<ArrayBuffer|null>, cancel() }.
  async function startRecording(opts) {
    const o = opts || {};
    const media = root.navigator && root.navigator.mediaDevices;
    if (!media || typeof media.getUserMedia !== "function") {
      throw Object.assign(new Error("This window cannot use the microphone."), { code: "mic_unavailable" });
    }
    const stream = await media.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }, video: false });
    const Ctx = root.AudioContext || root.webkitAudioContext;
    const ctx = new Ctx();
    await ctx.resume();
    const source = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    let frames = 0;
    let finished = false;
    const limit = ctx.sampleRate * MAX_SECONDS;
    node.onaudioprocess = function (event) {
      if (finished || frames >= limit) return;
      const data = event.inputBuffer.getChannelData(0).slice();
      chunks.push(data);
      frames += data.length;
      if (o.onLevel) o.onLevel(Math.min(1, rms(data) * 6));
      if (frames >= limit && o.onLimit) o.onLimit();
    };
    source.connect(node);
    node.connect(ctx.destination);

    async function teardown() {
      finished = true;
      stream.getTracks().forEach(function (t) { t.stop(); });
      try { node.disconnect(); source.disconnect(); } catch (_err) { /* already disconnected */ }
      const rate = ctx.sampleRate;
      await ctx.close().catch(function () {});
      return rate;
    }

    return {
      stop: async function () {
        if (finished) return null;
        const rate = await teardown();
        const total = Math.min(frames, rate * MAX_SECONDS);
        if (total < rate * 0.25) return null; // under a quarter second: treat as a tap
        const samples = new Float32Array(total);
        let at = 0;
        for (const c of chunks) {
          const take = Math.min(c.length, total - at);
          samples.set(c.subarray(0, take), at);
          at += take;
          if (at >= total) break;
        }
        chunks.length = 0;
        return encodeWav(samples, rate);
      },
      cancel: async function () {
        if (finished) return;
        await teardown();
        chunks.length = 0;
      },
    };
  }

  // Opt-in, AirPods-only hands-free turn detection. Audio is held in RAM.
  // RMS is a simple signal level threshold, NOT a wake-word or identity model.
  // Silence is discarded locally; only detected utterances reach hosted STT.
  // The caller must first verify the exact CoreAudio UID and microphone route.
  async function startHandsFree(opts) {
    const o = opts || {};
    const media = root.navigator && root.navigator.mediaDevices;
    if (!media || typeof media.getUserMedia !== "function") {
      throw Object.assign(new Error("Microphone unavailable"), { code: "mic_unavailable" });
    }
    const stream = await media.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      video: false,
    });
    const Ctx = root.AudioContext || root.webkitAudioContext;
    if (!Ctx) {
      stream.getTracks().forEach(function (t) { t.stop(); });
      throw new Error("Audio capture is not supported by this WebView.");
    }
    let ctx;
    try {
      ctx = new Ctx();
      await ctx.resume();
    } catch (err) {
      stream.getTracks().forEach(function (t) { t.stop(); });
      if (ctx) await ctx.close().catch(function () {});
      throw err;
    }
    const source = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const preroll = [];
    const chunks = [];
    let finished = false;
    let hearingSpeech = false;
    let hotFrames = 0;
    let quietFrames = 0;
    let frames = 0;
    (typeof stream.getAudioTracks === "function" ? stream.getAudioTracks() : []).forEach(function (track) {
      track.addEventListener("ended", function () {
        if (!finished && o.onError) o.onError();
      }, { once: true });
    });

    async function teardown() {
      finished = true;
      stream.getTracks().forEach(function (t) { t.stop(); });
      try { node.disconnect(); source.disconnect(); } catch (_err) { /* stopped */ }
      await ctx.close().catch(function () {});
    }
    async function finishUtterance() {
      if (finished) return;
      await teardown();
      if (frames < ctx.sampleRate * 0.35 || !o.onUtterance) return;
      const samples = new Float32Array(Math.min(frames, ctx.sampleRate * MAX_SECONDS));
      let offset = 0;
      chunks.forEach(function (chunk) {
        if (offset >= samples.length) return;
        const count = Math.min(chunk.length, samples.length - offset);
        samples.set(chunk.subarray(0, count), offset);
        offset += count;
      });
      o.onUtterance(encodeWav(samples, ctx.sampleRate));
    }
    node.onaudioprocess = function (event) {
      if (finished) return;
      const block = event.inputBuffer.getChannelData(0).slice();
      const level = rms(block);
      if (o.onLevel) o.onLevel(Math.min(1, level * 6));
      if (!hearingSpeech) {
        preroll.push(block);
        if (preroll.length > 4) preroll.shift();
        hotFrames = level >= 0.018 ? hotFrames + 1 : 0;
        if (hotFrames >= 2) {
          hearingSpeech = true;
          preroll.forEach(function (part) { chunks.push(part); frames += part.length; });
          preroll.length = 0;
        }
        return;
      }
      chunks.push(block);
      frames += block.length;
      quietFrames = level < 0.012 ? quietFrames + block.length : 0;
      if (
        (quietFrames >= ctx.sampleRate * 0.9 && frames >= ctx.sampleRate * 0.5) ||
        frames >= ctx.sampleRate * MAX_SECONDS
      ) {
        finishUtterance().catch(function () { if (o.onError) o.onError(); });
      }
    };
    source.connect(node);
    node.connect(ctx.destination);
    return {
      cancel: async function () {
        if (!finished) await teardown();
      },
    };
  }

  // One reply plays at a time; stop() is idempotent.
  function createPlayer() {
    let audio = null;
    let url = null;
    function stop() {
      if (audio) { audio.pause(); audio.src = ""; audio = null; }
      if (url) { URL.revokeObjectURL(url); url = null; }
    }
    return {
      play: function (blob, onEnd) {
        stop();
        url = URL.createObjectURL(blob);
        audio = new Audio(url);
        audio.addEventListener("ended", function () { stop(); if (onEnd) onEnd(); });
        audio.addEventListener("error", function () { stop(); if (onEnd) onEnd(); });
        return audio.play().catch(function () { stop(); if (onEnd) onEnd(); });
      },
      stop: stop,
      playing: function () { return Boolean(audio); },
    };
  }

  const api = {
    TARGET_RATE: TARGET_RATE,
    MAX_SECONDS: MAX_SECONDS,
    MAX_BYTES: MAX_BYTES,
    encodeWav: encodeWav,
    rms: rms,
    startRecording: startRecording,
    startHandsFree: startHandsFree,
    createPlayer: createPlayer,
  };
  root.AprilVoice = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
