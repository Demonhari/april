"use strict";

// April browser companion (phone). Same conversation model and design as the
// desktop shell, served by the private Cloud gateway over Tailscale.
//
// Reachable endpoints are only the gateway's: /v1/* (enrolment, devices,
// device actions, usage, transcription) and the allowlisted /core/* paths.
// Core tool approvals are deliberately not exposed to the phone; approvals
// here are for device actions only and always show the exact action first.
// No API response, audio or conversation is cached by the service worker.
(function () {
  const $ = function (id) { return document.getElementById(id); };
  let token = sessionStorage.getItem("april-token") || "";
  let conversationId = null;
  let streaming = null;
  let recorder = null;
  let recordStartedAt = 0;
  let toggleMode = false;
  let pendingVoice = false;
  let countdown = null;
  let mic = "idle";
  let online = true;
  let pendingActions = [];
  const shownActions = new Set();
  let lastError = false;
  let speaking = false;
  let readAloud = false;
  try { readAloud = localStorage.getItem("april.readAloud") === "1"; } catch (_e) { /* private mode */ }

  // --- small DOM helpers -----------------------------------------------------
  function h(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      const v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.indexOf("on") === 0) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : String(v));
    });
    (children || []).forEach(function (c) { if (c !== null && c !== undefined) node.append(c); });
    return node;
  }
  function button(label, fn, kind) {
    const b = h("button", { type: "button", class: "btn" + (kind ? " btn-" + kind : "") }, [label]);
    b.addEventListener("click", async function () {
      if (b.disabled) return;
      b.disabled = true;
      try { await fn(); } catch (e) { toast(e.message || "That did not work.", true); } finally { b.disabled = false; }
    });
    return b;
  }
  function toast(message, isError) {
    const node = h("div", { class: "toast" + (isError ? " toast-error" : ""), role: isError ? "alert" : "status", text: message });
    $("toasts").append(node);
    setTimeout(function () { node.classList.add("toast-out"); }, 3600);
    setTimeout(function () { node.remove(); }, 4000);
  }
  function confirmSheet(title, body, confirmLabel, detail, danger) {
    return new Promise(function (resolve) {
      const layer = h("div", { class: "modal-layer" });
      const dialog = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title });
      function done(v) { layer.remove(); resolve(v); }
      dialog.append(h("h2", { class: "modal-title", text: title }), body ? h("p", { class: "modal-body", text: body }) : null, detail || null,
        h("div", { class: "modal-actions" }, [button("Cancel", function () { done(false); }, "quiet"), button(confirmLabel, function () { done(true); }, danger ? "danger" : "primary")]));
      layer.append(dialog);
      layer.addEventListener("keydown", function (e) { if (e.key === "Escape") done(false); });
      document.body.append(layer);
      dialog.querySelector(".btn:last-child").focus();
    });
  }

  // --- API -------------------------------------------------------------------
  async function api(path, method, data, raw) {
    const headers = { Authorization: "Bearer " + token };
    if (data !== undefined && data !== null) headers["Content-Type"] = raw ? "audio/wav" : "application/json";
    let response;
    try {
      response = await fetch(path, { method: method || "GET", headers: headers, body: data === undefined || data === null ? undefined : raw ? data : JSON.stringify(data), cache: "no-store", redirect: "error" });
    } catch (_e) {
      setOnline(false);
      throw new Error("April is not reachable. Check that Tailscale is connected.");
    }
    setOnline(true);
    const payload = await response.json().catch(function () { return {}; });
    if (response.status === 401) lock("This phone is no longer paired. Pair it again with a new invitation.");
    if (!response.ok) {
      const msg = typeof payload.error === "string" ? payload.error : payload.error && payload.error.message ? payload.error.message : typeof payload.detail === "string" ? payload.detail : "Request failed (" + response.status + ")";
      throw new Error(msg);
    }
    return payload;
  }

  function setOnline(value) { if (online !== value) { online = value; renderState(); } }

  // --- state and orb -----------------------------------------------------------
  function orbState() {
    if (!online) return ["offline", "Offline"];
    if (mic === "listening") return ["listening", "Listening"];
    if (mic === "transcribing") return ["transcribing", "Transcribing"];
    if (speaking) return ["speaking", "Speaking"];
    if (streaming) return ["thinking", "Thinking"];
    if (pendingActions.length) return ["waiting", "Waiting for you"];
    if (lastError) return ["attention", "Needs attention"];
    return ["idle", "Ready"];
  }
  function renderState() {
    const s = orbState();
    $("app").dataset.orb = s[0];
    $("state-label").textContent = s[1];
    $("hero-state").textContent = s[1];
    $("attention").hidden = pendingActions.length === 0;
    $("attention").textContent = String(pendingActions.length);
    $("attention").setAttribute("aria-label", pendingActions.length + " device actions need approval");
    $("mic").setAttribute("aria-pressed", String(mic === "listening"));
    $("send").disabled = !streaming && !$("input").value.trim();
    $("send").classList.toggle("is-stop", Boolean(streaming));
    $("send").setAttribute("aria-label", streaming ? "Stop" : "Send");
    $("app").dataset.mode = $("timeline").children.length ? "chat" : "idle";
  }

  // --- conversation -------------------------------------------------------------
  function inline(node, text) {
    String(text).split(/(`[^`]+`|\*\*[^*]+\*\*)/g).forEach(function (part) {
      if (!part) return;
      if (part[0] === "`") node.append(h("code", { text: part.slice(1, -1) }));
      else if (part.indexOf("**") === 0) node.append(h("strong", { text: part.slice(2, -2) }));
      else node.append(document.createTextNode(part));
    });
    return node;
  }
  function markdown(text) {
    const frag = document.createDocumentFragment();
    const lines = String(text).split("\n");
    let i = 0;
    while (i < lines.length) {
      if (/^```/.test(lines[i])) {
        const code = []; i += 1;
        while (i < lines.length && !/^```/.test(lines[i])) { code.push(lines[i]); i += 1; }
        i += 1;
        frag.append(h("pre", { class: "md-code" }, [h("code", { text: code.join("\n") })]));
      } else if (/^\s*([-*]|\d+[.)])\s+/.test(lines[i])) {
        const ordered = /^\s*\d/.test(lines[i]);
        const list = h(ordered ? "ol" : "ul");
        while (i < lines.length && /^\s*([-*]|\d+[.)])\s+/.test(lines[i])) { list.append(inline(h("li"), lines[i].replace(/^\s*([-*]|\d+[.)])\s+/, ""))); i += 1; }
        frag.append(list);
      } else if (lines[i].trim()) {
        frag.append(inline(h("p"), lines[i].replace(/^#{1,4}\s+/, ""))); i += 1;
      } else i += 1;
    }
    return frag;
  }

  function addMessage(role, text, spoken) {
    const li = h("li", { class: "msg msg-" + role });
    const body = h("div", { class: "msg-body" });
    if (role === "user") body.textContent = text; else body.append(h("span", { class: "msg-thinking", text: "Thinking…" }));
    li.append(body);
    if (spoken) li.append(h("div", { class: "msg-meta", text: "Spoken" }));
    $("timeline").append(li);
    li.scrollIntoView({ block: "end" });
    renderState();
    return body;
  }
  function addCard(node) {
    const li = h("li", null, [node]);
    $("timeline").append(li);
    li.scrollIntoView({ block: "nearest" });
    renderState();
  }

  async function send(text, spoken) {
    if (streaming || !text.trim()) return;
    lastError = false;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    addMessage("user", text, spoken);
    const body = addMessage("assistant", "");
    let reply = "";
    const controller = new AbortController();
    streaming = controller;
    renderState();
    try {
      const response = await fetch("/core/chat/stream", {
        method: "POST", signal: controller.signal, cache: "no-store", redirect: "error",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, conversation_id: conversationId, mode: "standard" }),
      });
      setOnline(true);
      if (!response.ok || !response.body) {
        const p = await response.json().catch(function () { return {}; });
        throw new Error(typeof p.detail === "string" ? p.detail : "April could not answer (" + response.status + ").");
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const chunk = await reader.read();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true }).replace(/\r\n/g, "\n");
        let idx;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const frame = buffer.slice(0, idx); buffer = buffer.slice(idx + 2);
          const data = frame.split("\n").filter(function (l) { return l.indexOf("data:") === 0; }).map(function (l) { return l.slice(5).trim(); }).join("");
          if (!data) continue;
          let evt; try { evt = JSON.parse(data); } catch (_e) { continue; }
          const p = evt.payload || {};
          if (evt.event === "meta" && p.conversation_id) conversationId = p.conversation_id;
          if (evt.event === "token" && p.text) { reply += p.text; body.replaceChildren(markdown(reply)); }
          if (evt.event === "final_answer" && p.message && !reply) { reply = p.message; body.replaceChildren(markdown(reply)); }
          if (evt.event === "approval_required") addCard(h("article", { class: "card card-approval" }, [h("h3", { class: "card-title", text: "This needs approval on your Mac" }), h("p", { class: "card-status", text: "For safety, changes to your code and files are approved in April on the Mac, not from the phone." })]));
          if (evt.event === "error") throw new Error(p.message || p.error || "April could not answer.");
        }
      }
      if (!reply) body.replaceChildren(h("span", { class: "msg-noreply", text: "No reply." }));
      speak(reply);
    } catch (e) {
      if (e.name === "AbortError") { if (!reply) body.replaceChildren(h("span", { class: "msg-noreply", text: "Stopped." })); }
      else {
        if (!reply) body.replaceChildren(h("span", { class: "msg-noreply", text: "No reply." }));
        lastError = true;
        addCard(h("article", { class: "card card-error", role: "alert" }, [h("h3", { class: "card-title", text: "That didn't work" }), h("p", { class: "card-status", text: e.message })]));
      }
    } finally {
      streaming = null;
      renderState();
      refreshActions();
    }
  }

  function speak(text) {
    if (!readAloud || !text || !("speechSynthesis" in window)) return;
    const voice = speechSynthesis.getVoices().find(function (v) { return v.localService && v.lang.indexOf("en") === 0; });
    if (!voice) { toast("This phone has no offline English voice. Add one in system settings."); return; }
    const u = new SpeechSynthesisUtterance(text.slice(0, 3000));
    u.voice = voice;
    u.onend = function () { speaking = false; renderState(); };
    u.onerror = u.onend;
    speaking = true;
    renderState();
    speechSynthesis.speak(u);
  }

  // --- device actions (the only approvals on the phone) ------------------------
  function describeAction(t) {
    const a = t.action || {};
    return (a.capability || "device action").replace(/\./g, " ") + (a.device_name ? " on " + a.device_name : "");
  }
  function actionCard(t) {
    const card = h("article", { class: "card card-approval" });
    card.append(h("h3", { class: "card-title", text: "Needs your approval: " + describeAction(t) }));
    card.append(h("p", { class: "card-status", text: "One time, this exact action only. Approving is not proof it finished; April shows the result when the device reports back." }));
    const details = h("details", { class: "details" }, [h("summary", { text: "Exact action" }), h("pre", { class: "json", text: JSON.stringify(t.action, null, 2) + "\nSHA-256 " + t.digest })]);
    card.append(details);
    card.append(h("div", { class: "card-actions" }, [
      button("Cancel", async function () {
        await api("/v1/tasks/" + encodeURIComponent(t.id) + "/cancel", "POST");
        toast("Cancelled. Actions that already ran cannot be undone.");
        refreshActions();
      }, "quiet"),
      button("Approve", async function () {
        const ok = await confirmSheet("Approve this exact action?", describeAction(t), "Approve", h("pre", { class: "json", text: JSON.stringify(t.action, null, 2) }));
        if (!ok) return;
        await api("/v1/tasks/" + encodeURIComponent(t.id) + "/approve", "POST", { action_digest: t.digest });
        toast("Approved. Waiting for the device to report back.");
        card.replaceChildren(h("p", { class: "card-status", text: "Approved: " + describeAction(t) + ". Waiting for the result." }));
        refreshActions();
      }, "primary"),
    ]));
    return card;
  }

  async function refreshActions() {
    if (!token) return;
    try {
      const r = await api("/v1/tasks");
      pendingActions = (r.tasks || []).filter(function (t) { return t.state === "awaiting_approval"; });
      pendingActions.forEach(function (t) {
        if (shownActions.has(t.id) || !$("timeline").children.length) return;
        shownActions.add(t.id);
        addCard(actionCard(t));
      });
      renderState();
      renderSuggestions();
    } catch (_e) { /* polling stays quiet */ }
  }

  // --- voice -------------------------------------------------------------------
  function wav(samples, rate) {
    const ratio = rate / 16000, n = Math.min(Math.floor(samples.length / ratio), 499978), out = new ArrayBuffer(44 + n * 2), v = new DataView(out);
    const str = function (p, s) { for (let i = 0; i < s.length; i++) v.setUint8(p + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, 16000, true); v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, "data"); v.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) {
      const s0 = Math.floor(i * ratio), e0 = Math.max(s0 + 1, Math.floor((i + 1) * ratio));
      let t = 0, c = 0; for (let j = s0; j < e0 && j < samples.length; j++) { t += samples[j]; c += 1; }
      const x = Math.max(-1, Math.min(1, c ? t / c : 0)); v.setInt16(44 + i * 2, x < 0 ? x * 32768 : x * 32767, true);
    }
    return out;
  }

  async function startListening(mode) {
    if (recorder || streaming) return;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    toggleMode = mode === "toggle";
    let stream, ctx;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true }, video: false });
      ctx = new AudioContext(); await ctx.resume();
    } catch (e) {
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      toast(e.name === "NotAllowedError" ? "Microphone access was denied. Allow it in your browser settings." : "The microphone could not start.", true);
      return;
    }
    const source = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = []; let frames = 0; let done = false;
    node.onaudioprocess = function (e) {
      if (done || frames >= ctx.sampleRate * 30) return;
      const x = e.inputBuffer.getChannelData(0).slice(); chunks.push(x); frames += x.length;
      let sum = 0; for (let i = 0; i < x.length; i++) sum += x[i] * x[i];
      $("orb").style.setProperty("--level", Math.min(1, Math.sqrt(sum / x.length) * 6).toFixed(2));
      if (frames >= ctx.sampleRate * 30) finishListening();
    };
    source.connect(node); node.connect(ctx.destination);
    async function teardown() {
      done = true; stream.getTracks().forEach(function (t) { t.stop(); });
      try { node.disconnect(); source.disconnect(); } catch (_e) { /* ignore */ }
      const rate = ctx.sampleRate; await ctx.close().catch(function () {}); $("orb").style.setProperty("--level", "0"); return rate;
    }
    recorder = {
      finish: async function () {
        const rate = await teardown();
        const total = Math.min(frames, rate * 30);
        if (total < rate * 0.25) return null;
        const samples = new Float32Array(total); let at = 0;
        for (const c of chunks) { const n = Math.min(c.length, total - at); samples.set(c.subarray(0, n), at); at += n; if (at >= total) break; }
        return wav(samples, rate);
      },
      cancel: teardown,
    };
    recordStartedAt = Date.now();
    mic = "listening"; renderState();
    $("composer-hint").textContent = toggleMode ? "Listening. Tap the mic again to finish." : "Listening. Release to finish.";
  }

  async function finishListening() {
    if (!recorder) return;
    const r = recorder; recorder = null; toggleMode = false;
    const audio = await r.finish();
    if (!audio) { mic = "idle"; renderState(); $("composer-hint").textContent = "Hold a little longer to talk."; return; }
    mic = "transcribing"; renderState(); $("composer-hint").textContent = "Transcribing…";
    try {
      const result = await api("/v1/voice/transcribe", "POST", audio, true);
      $("input").value = result.text || "";
      pendingVoice = true;
      autosize();
      startCountdown();
    } catch (e) {
      $("composer-hint").textContent = "Transcription failed: " + e.message;
    } finally { mic = "idle"; renderState(); }
  }

  async function cancelListening() {
    if (!recorder) return;
    const r = recorder; recorder = null; await r.cancel();
    mic = "idle"; renderState(); $("composer-hint").textContent = "Cancelled.";
  }

  function startCountdown() {
    stopCountdown();
    let left = 2;
    const tick = function () {
      $("composer-hint").replaceChildren(h("span", { class: "countdown" }, ["Sending in " + left + "s. Edit to cancel. ", h("button", { type: "button", text: "Send now", onclick: submit })]));
    };
    tick();
    countdown = setInterval(function () { left -= 1; if (left <= 0) { stopCountdown(); submit(); } else tick(); }, 1000);
  }
  function stopCountdown(message) {
    if (countdown) { clearInterval(countdown); countdown = null; if (message) $("composer-hint").textContent = message; }
  }

  // --- composer ----------------------------------------------------------------
  function autosize() { const i = $("input"); i.style.height = "auto"; i.style.height = Math.min(180, i.scrollHeight) + "px"; renderState(); }
  function submit() {
    if (streaming) { streaming.abort(); return; }
    const text = $("input").value;
    if (!text.trim()) return;
    const spoken = pendingVoice;
    $("input").value = ""; pendingVoice = false; stopCountdown(); autosize();
    $("composer-hint").textContent = "Hold the mic to talk. Recording stops at 30 seconds.";
    send(text.trim(), spoken);
  }

  // --- sheets ------------------------------------------------------------------
  function sheet(title, build) {
    const layers = $("layers");
    layers.replaceChildren();
    const body = h("div", { class: "sheet-body" });
    const panel = h("section", { class: "sheet sheet-solo", role: "dialog", "aria-modal": "true", "aria-label": title }, [
      h("div", { class: "panel-head" }, [h("h2", { class: "panel-title", text: title }), h("button", { type: "button", class: "icon-btn", "aria-label": "Close", text: "✕", onclick: function () { layers.replaceChildren(); } })]),
      body,
    ]);
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape") layers.replaceChildren(); });
    layers.append(h("div", { class: "scrim", onclick: function () { layers.replaceChildren(); } }), panel);
    Promise.resolve(build(body)).catch(function (e) { body.append(h("p", { class: "help", text: e.message })); });
    panel.querySelector("button").focus();
  }

  function openMenu() {
    sheet("April", function (body) {
      const list = h("div", { class: "menu-list" });
      [["Device actions", openActions], ["Devices", openDevices], ["Memory", openMemory], ["Reminders and today", openReminders], ["Usage", openUsage], ["Voice", openVoice]].forEach(function (item) {
        list.append(h("button", { type: "button", class: "list-row", onclick: item[1] }, [h("span", { class: "grow", text: item[0] })]));
      });
      body.append(list,
        h("h4", { text: "Safety" }),
        button("Emergency stop", async function () {
          const ok = await confirmSheet("Stop new device actions?", "Actions already running may finish. Resuming needs the server console.", "Stop", null, true);
          if (!ok) return;
          await api("/v1/emergency-stop", "POST");
          toast("New device actions stopped.");
        }, "danger"),
        h("h4", { text: "This phone" }),
        button("Lock and forget this phone", function () { lock("Locked. Pair again with a new invitation, and revoke the old one on the server."); }, "quiet"));
    });
  }

  function openActions() {
    sheet("Device actions", async function (body) {
      const r = await api("/v1/tasks");
      const tasks = r.tasks || [];
      if (!tasks.length) body.append(h("p", { class: "empty", text: "No device actions." }));
      tasks.forEach(function (t) {
        if (t.state === "awaiting_approval") { body.append(actionCard(t)); return; }
        body.append(h("article", { class: "card" }, [
          h("div", { class: "row" }, [h("h3", { class: "card-title grow", text: describeAction(t) }), h("span", { class: "badge", "data-tone": t.state === "completed" ? "ok" : t.state === "failed" ? "bad" : null, text: t.state.replace(/_/g, " ") })]),
          t.result ? h("details", { class: "details" }, [h("summary", { text: "Result" }), h("pre", { class: "json", text: JSON.stringify(t.result, null, 2) })]) : null,
          ["ready", "dispatched", "running"].indexOf(t.state) >= 0 ? h("div", { class: "card-actions" }, [button("Cancel", async function () { await api("/v1/tasks/" + encodeURIComponent(t.id) + "/cancel", "POST"); toast("Cancellation requested."); openActions(); }, "small")]) : null,
        ]));
      });
    });
  }

  function openDevices() {
    sheet("Devices", async function (body) {
      const r = await api("/v1/devices");
      (r.devices || []).forEach(function (d) {
        const actions = [];
        if (!d.revoked && d.role === "worker") actions.push(button("Get system info", async function () {
          await api("/v1/tasks", "POST", { device_id: d.id, capability: "system.info", arguments: {} });
          toast("Requested. Approve it under Device actions.");
          refreshActions();
        }, "small"));
        if (!d.revoked) actions.push(button("Revoke", async function () {
          const ok = await confirmSheet("Revoke " + d.name + "?", "It will no longer be able to reach April.", "Revoke", null, true);
          if (!ok) return;
          await api("/v1/devices/" + encodeURIComponent(d.id) + "/revoke", "POST");
          toast("Revoked."); openDevices();
        }, "small"));
        body.append(h("article", { class: "card" }, [
          h("div", { class: "row" }, [h("h3", { class: "card-title grow", text: d.name }), h("span", { class: "badge", "data-tone": d.revoked ? "bad" : "ok", text: d.revoked ? "Revoked" : d.role })]),
          actions.length ? h("div", { class: "card-actions" }, actions) : null,
        ]));
      });
      if (!(r.devices || []).length) body.append(h("p", { class: "empty", text: "No devices paired." }));
    });
  }

  function openMemory() {
    sheet("Memory", function (body) {
      const q = h("input", { class: "input grow", type: "search", placeholder: "Search memory", "aria-label": "Search memory" });
      const results = h("div");
      async function search() {
        const r = await api("/core/memory/search?q=" + encodeURIComponent(q.value.trim() || "*"));
        results.replaceChildren();
        const items = r.results || [];
        if (!items.length) results.append(h("p", { class: "empty", text: "Nothing stored matches." }));
        items.forEach(function (m) { results.append(h("article", { class: "card" }, [h("p", { text: m.content }), h("p", { class: "help", text: m.reason ? "Why: " + m.reason : "" })])); });
      }
      q.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); search(); } });
      body.append(h("div", { class: "row" }, [q, button("Search", search)]), results,
        h("h4", { text: "Export" }), h("p", { class: "help", text: "Downloads everything April remembers. Keep the file private." }),
        button("Export memory", async function () {
          const data = await api("/core/memory/export");
          const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
          const a = h("a", { href: url, download: "april-memory-export.json" }); document.body.append(a); a.click(); a.remove();
          setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
        }, "small"));
      return search();
    });
  }

  function openReminders() {
    sheet("Reminders and today", async function (body) {
      try {
        const b = await api("/core/scheduler/briefing/preview");
        body.append(h("article", { class: "card" }, [h("p", { class: "card-title", text: b.title || "Today" }), h("div", { class: "msg-body" }, [markdown(b.body || "")])]));
      } catch (_e) { body.append(h("p", { class: "help", text: "Briefing unavailable." })); }
      const r = await api("/core/reminders");
      const list = r.reminders || [];
      body.append(h("h4", { text: "Reminders" }));
      if (!list.length) body.append(h("p", { class: "empty", text: "No reminders." }));
      list.forEach(function (rem) {
        body.append(h("div", { class: "row card" }, [h("span", { class: "grow", text: rem.content }), h("span", { class: "help", text: rem.due_at ? new Date(rem.due_at).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "No time" }),
          button("Delete", async function () { await api("/core/reminders/" + encodeURIComponent(rem.id), "DELETE"); toast("Deleted."); openReminders(); }, "small")]));
      });
      const content = h("input", { class: "input grow", placeholder: "Call Arun", "aria-label": "Reminder" });
      const due = h("input", { class: "input", type: "datetime-local", "aria-label": "When" });
      body.append(h("h4", { text: "New reminder" }), h("div", { class: "row" }, [content, due]), button("Add reminder", async function () {
        if (!content.value.trim()) { content.focus(); return; }
        await api("/core/reminders", "POST", { content: content.value.trim(), due_at: due.value ? new Date(due.value).toISOString() : null });
        toast("Reminder added."); openReminders();
      }, "primary"));
    });
  }

  function flatten(obj, prefix, out) {
    Object.keys(obj || {}).forEach(function (k) {
      const v = obj[k];
      const key = prefix ? prefix + " " + k : k;
      if (v && typeof v === "object" && !Array.isArray(v)) flatten(v, key, out);
      else out.push([key.replace(/_/g, " "), Array.isArray(v) ? v.join(", ") : String(v)]);
    });
    return out;
  }
  function openUsage() {
    sheet("Usage", async function (body) {
      const r = await api("/v1/usage");
      const dl = h("dl", { class: "kv-plain" });
      flatten(r, "", []).forEach(function (pair) { dl.append(h("dt", { text: pair[0] }), h("dd", { text: pair[1] })); });
      body.append(h("p", { class: "help", text: "Free-provider quotas for the phone service. No paid fallback is used." }), dl);
    });
  }

  function openVoice() {
    sheet("Voice", function (body) {
      const box = h("input", { type: "checkbox", id: "read-aloud", checked: readAloud });
      box.addEventListener("change", function () {
        readAloud = box.checked;
        try { localStorage.setItem("april.readAloud", readAloud ? "1" : "0"); } catch (_e) { /* private mode */ }
      });
      body.append(h("p", { class: "help", text: "Hold the mic or the orb to talk. Audio is sent once to the April server for transcription and is not stored. You check the words before they are sent." }),
        h("label", { class: "switch", for: "read-aloud" }, ["Read replies aloud with this phone's built-in voice", box]),
        h("p", { class: "help", text: "Uses your phone's offline system voice, not an AI model. Wake word and background listening are not available on the phone." }));
    });
  }

  // --- suggestions, pairing, boot -----------------------------------------------
  function renderSuggestions() {
    const host = $("suggestions");
    host.replaceChildren();
    if (pendingActions.length) host.append(h("button", { type: "button", class: "suggestion is-attention", text: pendingActions.length + " device action" + (pendingActions.length === 1 ? "" : "s") + " waiting", onclick: openActions }));
    host.append(h("button", { type: "button", class: "suggestion", text: "What's on today?", onclick: function () { send("What's on today?", false); } }));
    host.append(h("button", { type: "button", class: "suggestion", text: "Search my memory", onclick: openMemory }));
  }

  function view() {
    const paired = Boolean(token);
    $("pair").hidden = paired;
    $("topbar").hidden = !paired;
    $("main").hidden = !paired;
    $("footer").hidden = !paired;
    if (paired) { renderState(); renderSuggestions(); }
  }

  function lock(message) {
    token = ""; conversationId = null;
    try { sessionStorage.removeItem("april-token"); } catch (_e) { /* ignore */ }
    if (recorder) cancelListening();
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    $("timeline").replaceChildren(); $("input").value = ""; $("layers").replaceChildren();
    $("pair-status").textContent = message || "";
    view();
  }

  $("pair-connect").addEventListener("click", async function () {
    const status = $("pair-status");
    status.textContent = "Connecting…";
    try {
      const response = await fetch("/v1/enroll", { method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", redirect: "error",
        body: JSON.stringify({ name: $("pair-name").value, invitation: $("pair-invite").value }) });
      const r = await response.json().catch(function () { return {}; });
      if (!response.ok) throw new Error(typeof r.detail === "string" ? r.detail : r.error || "Pairing failed.");
      if (r.role !== "controller") throw new Error("That invitation is not for a controller. Revoke this enrolment on the server.");
      token = r.token;
      sessionStorage.setItem("april-token", token);
      $("pair-invite").value = "";
      status.textContent = "";
      toast("Connected. Server key: " + String(r.server_public_key || "").slice(0, 16) + "…");
      view();
      refreshActions();
    } catch (e) { status.textContent = e.message; }
  });

  $("composer").addEventListener("submit", function (e) { e.preventDefault(); submit(); });
  $("input").addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } });
  $("input").addEventListener("input", function () { autosize(); if (countdown) stopCountdown("Edited. Tap send when ready."); if (!$("input").value) pendingVoice = false; });
  [$("orb"), $("mic")].forEach(function (target) {
    target.addEventListener("pointerdown", function (e) {
      e.preventDefault();
      if (speaking) { speechSynthesis.cancel(); speaking = false; renderState(); return; }
      if (recorder && toggleMode) { finishListening(); return; }
      startListening("hold");
    });
    target.addEventListener("pointerup", function () {
      if (!recorder || toggleMode) return;
      if (Date.now() - recordStartedAt < 350) { toggleMode = true; $("composer-hint").textContent = "Listening. Tap the mic again to finish."; }
      else finishListening();
    });
    target.addEventListener("keydown", function (e) {
      if (e.key !== " " && e.key !== "Enter") return;
      e.preventDefault();
      if (recorder) finishListening(); else startListening("toggle");
    });
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") { if (recorder) cancelListening(); else if (countdown) stopCountdown("Not sent."); } });
  document.addEventListener("visibilitychange", function () { $("app").classList.toggle("is-hidden", document.hidden); if (document.hidden && recorder) cancelListening(); });
  window.addEventListener("pagehide", function () { if (recorder) cancelListening(); if ("speechSynthesis" in window) speechSynthesis.cancel(); });
  $("menu-open").addEventListener("click", openMenu);
  $("attention").addEventListener("click", openActions);

  const hour = new Date().getHours();
  $("greeting").textContent = (hour < 12 ? "Good morning." : hour < 18 ? "Good afternoon." : "Good evening.") + " What would you like to work on?";
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(function () { /* online use still works */ });
  view();
  if (token) refreshActions();
  setInterval(function () { if (!document.hidden && token) refreshActions(); }, 15000);
})();
