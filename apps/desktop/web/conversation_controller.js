"use strict";
(function (root) {
  const ALLOWED = new Set(["off", "greeting", "listening", "transcribing", "thinking", "speaking", "ending"]);
  const FATAL_DICTATION = new Set(["on_device_unavailable", "permission_denied", "helper_unavailable"]);
  const DICTATION_FAILURE = "I can't use on-device dictation right now. Check Settings, Voice.";

  class ConversationController {
    constructor(deps) {
      this.d = deps;
      this.state = "off";
      this.closed = false;
      this.busy = false;
      this.timeoutMs = 60000;
      this.silenceMs = 0;
      this.timer = null;
      this.routeTimer = null;
      this.expectedSeq = 0;
      this.chatVisible = true;
      this.operationSeq = 0;
      this.listenSeq = 0;
      this.deliveryId = null;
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
      this.silenceMs = 0;
      this.timeoutMs = ({30: 30000, 60: 60000, 120: 120000, 300: 300000, 600: 600000})[o.timeout] || 60000;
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
      if (this.closed) return;
      const speechDone = await this.d.waitSpeechDone(this.expectedSeq);
      if (speechDone === false) return this.end("system_error");
      if (this.closed) return;
      await this.d.delay(400);
      if (this.closed) return;
      if (!await this.d.checkRoute()) return this.end("route_changed");
      this._monitorRoute();
      const listenSeq = ++this.listenSeq;
      this._set("listening");
      const startedAt = this.d.now();
      let response;
      try { response = await this.d.listen(); }
      catch (_error) { response = { ok: false, reason: "helper_unavailable" }; }
      if (this.closed || listenSeq !== this.listenSeq) return;
      const elapsed = Math.max(1000, Math.min(32000, this.d.now() - startedAt));
      if (!response || response.ok !== true) {
        const reason = response && response.reason || "helper_unavailable";
        if (reason === "cancelled") return;
        if (reason === "no_speech" || reason === "timeout") {
          this.silenceMs += elapsed;
          if (this.silenceMs >= this.timeoutMs) return this.end("silence_timeout");
          return this._listenAfterSpeech();
        }
        if (FATAL_DICTATION.has(reason)) {
          try { await this.d.speakFixed(DICTATION_FAILURE); }
          catch (_error) { /* The approved output may be unavailable. */ }
        }
        return this.end("stt_failure");
      }
      const text = String(response.text || "").trim();
      if (!text || text.replace(/[^\p{L}\p{N}]/gu, "").length < 2) {
        this.silenceMs += elapsed;
        if (this.silenceMs >= this.timeoutMs) return this.end("silence_timeout");
        return this._listenAfterSpeech();
      }
      this.silenceMs = 0;
      return this._utterance(text);
    }
    _monitorRoute() {
      if (this.routeTimer) this.d.clearTimer(this.routeTimer);
      this.routeTimer = this.d.setTimer(async () => {
        if (this.closed || this.state === "off") return;
        if (!await this.d.checkRoute()) return this.end("route_changed");
        this._monitorRoute();
      }, 1500);
    }
    async _utterance(text) {
      if (this.closed || this.busy || this.state !== "listening") return;
      const operation = ++this.operationSeq;
      this.busy = true;
      if (this.routeTimer) this.d.clearTimer(this.routeTimer);
      this._set("transcribing");
      if (this.closed || operation !== this.operationSeq) return;
      const command = this.d.matchCommand(text);
      if (command) {
        this.busy = false;
        await this.d.command(command);
        if (command === "end_conversation") return this.end("goodbye");
        if (command === "stop_speaking") return;
        if (!this.closed) await this._listenAfterSpeech();
        return;
      }
      this._set("thinking");
      let speechQueue = Promise.resolve();
      let streamSpoken = false;
      let answerAnnounced = false;
      const speechStream = typeof root.AprilSpeechStream === "function" ? new root.AprilSpeechStream(1500) : null;
      try {
        const onToken = speechStream ? (token) => {
          if (!answerAnnounced && this.d.answerStarted) {
            answerAnnounced = true;
            this.d.answerStarted();
          }
          const chunks = speechStream.push(token);
          chunks.forEach((chunk) => {
            streamSpoken = true;
            speechQueue = speechQueue.then(async () => {
              if (this.closed || operation !== this.operationSeq) return;
              this._set("speaking");
              this.expectedSeq = Number(await this._speakChunk(chunk) || this.expectedSeq);
            });
          });
        } : null;
        if (this.d.providerStarted) this.d.providerStarted();
        const result = await this.d.send(text, "voice", onToken);
        if (this.closed || operation !== this.operationSeq) return;
        if (!result || !result.ok || !result.reply) {
          if (speechStream) speechStream.cancel();
          if (streamSpoken) {
            this.operationSeq += 1;
            await this.d.stopSpeech();
            await speechQueue.catch(() => {});
          }
          if (this.deliveryId && this.d.endReply) {
            await this.d.endReply(this.deliveryId);
            this.deliveryId = null;
          }
          await this.d.speakFixed("ChatGPT isn't connected. Open Connections to sign in.");
          return this.end("provider_unavailable");
        }
        if (result.needsApproval) {
          if (speechStream) speechStream.cancel();
          if (streamSpoken) {
            this.operationSeq += 1;
            await this.d.stopSpeech();
            await speechQueue.catch(() => {});
          }
          this.chatVisible = true;
          this.d.onChatVisible(true);
          await this.d.speakFixed("That needs your approval in chat.");
          this.expectedSeq = Number(await this.d.speechSequence() || this.expectedSeq);
          this.busy = false;
          return this._listenAfterSpeech();
        }
        if (!answerAnnounced && this.d.answerStarted) {
          answerAnnounced = true;
          this.d.answerStarted();
        }
        if (this.d.answerComplete) this.d.answerComplete();
        if (speechStream) {
          speechStream.finish().forEach((chunk) => {
            streamSpoken = true;
            speechQueue = speechQueue.then(async () => {
              if (this.closed || operation !== this.operationSeq) return;
              this._set("speaking");
              this.expectedSeq = Number(await this._speakChunk(chunk) || this.expectedSeq);
            });
          });
        }
        await speechQueue;
        if (this.deliveryId && this.d.endReply) {
          await this.d.endReply(this.deliveryId);
          this.deliveryId = null;
        }
        if (!streamSpoken) {
          this._set("speaking");
          this.expectedSeq = Number(await this.d.speak(result.reply) || this.expectedSeq);
        }
        if (this.closed || operation !== this.operationSeq) return;
        this.busy = false;
        await this._listenAfterSpeech();
      } catch (_error) {
        if (speechStream) speechStream.cancel();
        if (streamSpoken) {
          this.operationSeq += 1;
          await this.d.stopSpeech();
          await speechQueue.catch(() => {});
        }
        if (this.deliveryId && this.d.endReply) {
          await this.d.endReply(this.deliveryId);
          this.deliveryId = null;
        }
        try { await this.d.speakFixed("ChatGPT isn't connected. Open Connections to sign in."); }
        catch (_speechError) { /* Do not retry speech through another lane. */ }
        await this.end("provider_unavailable");
      }
    }
    async _speakChunk(text) {
      if (this.d.beginReply && this.d.speakChunk) {
        if (!this.deliveryId) {
          const prepared = await this.d.beginReply(text);
          if (!prepared || prepared.ok !== true || !prepared.delivery_id) {
            throw new Error("speech_delivery_unavailable");
          }
          this.deliveryId = String(prepared.delivery_id);
        }
        return this.d.speakChunk(text, this.deliveryId);
      }
      return this.d.speak(text);
    }
    async interrupt() {
      if (this.state === "off") return false;
      this.operationSeq += 1;
      this.listenSeq += 1;
      if (this.d.interruptTurn) this.d.interruptTurn();
      if (this.d.cancelListen) await this.d.cancelListen();
      await this.d.stopSpeech();
      if (this.deliveryId && this.d.endReply) {
        await this.d.endReply(this.deliveryId);
        this.deliveryId = null;
      }
      this.expectedSeq = Number(await this.d.speechSequence() || this.expectedSeq);
      this.busy = false;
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
      if (this.routeTimer) this.d.clearTimer(this.routeTimer);
      if (this.d.cancelListen) await this.d.cancelListen();
      await this.d.stopSpeech();
      if (this.deliveryId && this.d.endReply) {
        await this.d.endReply(this.deliveryId);
        this.deliveryId = null;
      }
      await this.d.native.conversation_end(reason);
      this.busy = false;
      this._set("off");
    }
    setChatVisible(visible) { this.chatVisible = Boolean(visible); this.d.onChatVisible(this.chatVisible); }
  }
  root.AprilConversationController = ConversationController;
  if (typeof module !== "undefined" && module.exports) module.exports = ConversationController;
})(typeof window !== "undefined" ? window : globalThis);
