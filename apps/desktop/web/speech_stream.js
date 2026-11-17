"use strict";
(function (root) {
  const CODE = "I've put the code in chat.";
  const REST = "The rest is in chat.";
  const MAX = 1500;

  class SpeechStream {
    constructor(limit) {
      this.limit = Math.max(1, Math.min(MAX, Number(limit) || MAX));
      this.pending = "";
      this.fenced = false;
      this.codeNotice = false;
      this.truncated = false;
      this.done = false;
      this.spoken = 0;
      this.started = false;
      this.held = [];
    }
    _flushHeld(out, force) {
      if (!this.held.length) return;
      const text = this.held.join(" ");
      const separator = this.started ? 1 : 0;
      if (this.spoken + separator + text.length <= this.limit) {
        out.push(...this.held);
        this.spoken += separator + text.length;
        this.started = true;
        this.held = [];
        return;
      }
      if (!force) return;
      const available = Math.max(0, this.limit - this.spoken - separator - REST.length - 1);
      let accepted = 0;
      for (const sentence of this.held) {
        const next = sentence.length + (accepted || this.started ? 1 : 0);
        if (accepted + next > available) break;
        out.push(sentence);
        accepted += next;
      }
      this.spoken += accepted;
      if (!this.truncated) {
        out.push(REST);
        this.spoken += (this.started || accepted ? 1 : 0) + REST.length;
        this.truncated = true;
      }
      this.held = [];
      this.done = true;
      this.pending = "";
    }
    _emit(text, out) {
      const value = String(text || "").trim();
      if (!value || this.done) return;
      const separator = this.started ? 1 : 0;
      const candidates = this.held.concat(value);
      const total = candidates.join(" ").length;
      if (this.spoken + separator + total <= this.limit - REST.length - 1) {
        out.push(...candidates);
        this.spoken += separator + total;
        this.started = true;
        this.held = [];
      } else if (this.spoken + separator + total <= this.limit) {
        this.held = candidates;
      } else {
        this.held = candidates;
        this._flushHeld(out, true);
      }
    }
    _drain(final) {
      const out = [];
      let source = this.pending;
      this.pending = "";
      let visible = "";
      let cursor = 0;
      let opened = false;
      const fence = /```/g;
      let match;
      while ((match = fence.exec(source))) {
        if (this.fenced) {
          this.fenced = false;
          if (!this.codeNotice) { this._emit(CODE, out); this.codeNotice = true; }
        } else {
          visible += source.slice(cursor, match.index);
          this.fenced = true;
          opened = true;
        }
        cursor = match.index + match[0].length;
      }
      if (!this.fenced) visible += source.slice(cursor);
      if (this.done) return out;
      const boundary = final || opened;
      const boundaryPattern = /(?:[.!?](?:[\"')\]]*)\s+|\n+)/g;
      let emittedThrough = 0;
      while ((match = boundaryPattern.exec(visible))) {
        const end = match.index + match[0].trimEnd().length;
        this._emit(visible.slice(emittedThrough, end), out);
        emittedThrough = boundaryPattern.lastIndex;
        if (this.done) return out;
      }
      const remaining = visible.slice(emittedThrough);
      if (boundary && remaining.trim()) {
        this._emit(remaining, out);
      } else {
        this.pending = remaining;
      }
      if (final && !this.done) this._flushHeld(out, true);
      return out;
    }
    push(token) {
      if (this.done) return [];
      this.pending += String(token || "");
      return this._drain(false);
    }
    finish() { return this.done ? [] : this._drain(true); }
    cancel() { this.pending = ""; this.done = true; }
  }
  root.AprilSpeechStream = SpeechStream;
  if (typeof module !== "undefined" && module.exports) module.exports = SpeechStream;
})(typeof window !== "undefined" ? window : globalThis);
