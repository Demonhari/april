"use strict";
(function (root) {
  const ALLOWED = new Set(["off", "greeting", "listening", "transcribing", "thinking", "speaking", "ending"]);
  class ConversationController {
    constructor(deps) {
      this.d = deps;
      this.state = "off";
      this.recorder = null;
      this.recorderPromise = null;
      this.closed = false;
      this.busy = false;
      this.lastSpeech = 0;
      this.timeoutMs = 60000;
      this.timer = null;
      this.routeTimer = null;
      this.expectedSeq = 0;
      this.chatVisible = true;
      this.operationSeq = 0;
      this.listenSeq = 0;
    }
    _set(next) {
      if (!ALLOWED.has(next)) throw new Error("invalid conversation state");
      this.state = next;
      this.d.onState(next);
    }
    async start(options) {
      if (this.state !== "off") return false;
      const o = options || {};
      if (o.enabled !== true || o.consent !== true) return false;
      const started = await this.d.native.conversation_start();
      if (!started || !started.ok || !started.input_ready || !started.output_ready) return false;
      this.closed = false;
      this.timeoutMs = ({30: 30000, 60: 60000, 120: 120000})[o.timeout] || 60000;
      this.chatVisible = false;
      this._set("greeting");
      this.expectedSeq = Number(started.speech_done_seq || 0);
      this._monitorRoute();
      try {
        if (!o.greetingAlreadyPlayed) {
          this.expectedSeq = Number(await this.d.speakFixed("Welcome back sir.") || this.expectedSeq);
        }
        await this._listenAfterSpeech();
        return this.state !== "off";
      } catch (_error) {
        await this.end("system_error");
        return false;
      }
    }
    async _listenAfterSpeech() {
      if (this.recorderPromise) await this.recorderPromise.catch(() => {});
      if (this.closed) return;
      const seq = this.expectedSeq;
      const speechDone = await this.d.waitSpeechDone(seq);
      if (speechDone === false) return this.end("system_error");
      if (this.closed) return;
      await this.d.delay(400);
      if (this.closed) return;
      if (!await this.d.checkRoute()) return this.end("route_changed");
      this._monitorRoute();
      this.lastSpeech = this.d.now();
      this._set("listening");
      this._armTimeout();
      const listen = ++this.listenSeq;
      try {
        const opening = Promise.resolve(this.d.record(
          (wav) => this._utterance(wav), () => this.end("capture_error"),
        ));
        this.recorderPromise = opening;
        const recorder = await opening;
        if (this.recorderPromise === opening) this.recorderPromise = null;
        if (this.closed || listen !== this.listenSeq) {
          await recorder.cancel();
          return;
        }
        this.recorder = recorder;
      } catch (_error) {
        this.recorderPromise = null;
        await this.end("capture_error");
      }
    }
    _armTimeout() {
      if (this.timer) this.d.clearTimer(this.timer);
      this.timer = this.d.setTimer(async () => {
        if (!this.busy && this.d.now() - this.lastSpeech >= this.timeoutMs) return this.end("silence_timeout");
      }, this.timeoutMs);
    }
    _monitorRoute() {
      if (this.routeTimer) this.d.clearTimer(this.routeTimer);
      this.routeTimer = this.d.setTimer(async () => {
        if (this.closed || this.state === "off") return;
        if (!await this.d.checkRoute()) return this.end("route_changed");
        this._monitorRoute();
      }, 1500);
    }
    async _utterance(wav) {
      if (this.closed || this.busy || this.state !== "listening") return;
      const operation = ++this.operationSeq;
      this.busy = true;
      if (this.timer) this.d.clearTimer(this.timer);
      if (this.routeTimer) this.d.clearTimer(this.routeTimer);
      this.recorder = null;
      this.lastSpeech = this.d.now();
      this._set("transcribing");
      let text;
      try { text = String(await this.d.transcribe(wav) || "").trim(); }
      catch (_error) {
        try { await this.d.speakFixed("I couldn't transcribe that. Conversation Mode is ending."); }
        catch (_speechError) { /* Native output may already be unavailable. */ }
        await this.end("stt_failure");
        return;
      }
      if (this.closed || operation !== this.operationSeq) return;
      if (text.replace(/[^\p{L}\p{N}]/gu, "").length < 2) {
        this.busy = false;
        await this._listenAfterSpeech();
        return;
      }
      const command = this.d.matchCommand(text);
      if (command) {
        this.busy = false;
        await this.d.command(command);
        if (command === "end_conversation") return this.end("goodbye");
        if (command === "stop_speaking") return;
        if (this.closed) return;
        await this._listenAfterSpeech();
        return;
      }
      this._set("thinking");
      try {
        const result = await this.d.send(text, "voice");
        if (this.closed || operation !== this.operationSeq) return;
        if (!result || !result.ok || !result.reply) {
          await this.d.speakFixed("ChatGPT isn't connected. Open Connections to sign in.");
          return this.end("provider_unavailable");
        }
        if (result.needsApproval) {
          this.chatVisible = true;
          this.d.onChatVisible(true);
          await this.d.speakFixed("That needs your approval in chat.");
          this.expectedSeq = Number(await this.d.speechSequence() || this.expectedSeq);
          this.busy = false;
          await this._listenAfterSpeech();
          return;
        }
        this._set("speaking");
        this.expectedSeq = Number(await this.d.speak(result.reply) || this.expectedSeq);
        if (this.closed || operation !== this.operationSeq) return;
        this.busy = false;
        await this._listenAfterSpeech();
      } catch (_error) {
        try { await this.d.speakFixed("ChatGPT isn't connected. Open Connections to sign in."); }
        catch (_speechError) { /* Do not retry speech through another lane. */ }
        await this.end("provider_unavailable");
      }
    }
    async interrupt() {
      if (this.state === "off") return false;
      this.operationSeq += 1;
      this.listenSeq += 1;
      if (this.d.interruptTurn) this.d.interruptTurn();
      await this.d.stopSpeech();
      this.expectedSeq = Number(await this.d.speechSequence() || this.expectedSeq);
      this.busy = false;
      if (this.recorder) { await this.recorder.cancel(); this.recorder = null; }
      await this._listenAfterSpeech();
      return true;
    }
    async end(reason) {
      if (this.state === "off" || this.closed) return;
      this.closed = true;
      this.operationSeq += 1;
      this.listenSeq += 1;
      if (this.d.interruptTurn) this.d.interruptTurn();
      this._set("ending");
      if (this.timer) this.d.clearTimer(this.timer);
      if (this.recorder) { await this.recorder.cancel(); this.recorder = null; }
      await this.d.stopSpeech();
      await this.d.native.conversation_end(reason);
      this.busy = false;
      this._set("off");
    }
    setChatVisible(visible) { this.chatVisible = Boolean(visible); this.d.onChatVisible(this.chatVisible); }
  }
  root.AprilConversationController = ConversationController;
  if (typeof module !== "undefined" && module.exports) module.exports = ConversationController;
})(typeof window !== "undefined" ? window : globalThis);
