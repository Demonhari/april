"use strict";

// Authenticated Core client for the assistant shell.
//
// The bearer token lives only inside the closure created by createCoreClient.
// It is never written to storage, the DOM, a URL built here, or a log.
// Every newer contract (docs/assistant-ui-contracts.md) is used only when
// GET /capabilities advertises it; otherwise the client falls back to the
// endpoints Core already has, and says so instead of pretending.
(function (root) {
  // --- pure helpers (unit tested) -------------------------------------------
  function errorFrom(status, data) {
    if (data && typeof data === "object") {
      if (data.error && typeof data.error === "object") {
        return { code: String(data.error.code || "http_" + status), message: String(data.error.message || "") };
      }
      if (typeof data.error === "string") return { code: "http_" + status, message: data.error };
      if (typeof data.detail === "string") return { code: data.detail, message: data.detail };
    }
    if (status === 0) return { code: "network", message: "April Core is not reachable." };
    if (status === 401 || status === 403) return { code: "auth", message: "Authentication failed. Reopen April." };
    return { code: "http_" + status, message: "Request failed (" + status + ")." };
  }

  const DEV_STATE = {
    pending_approval: "waiting_for_you",
    running: "running",
    review: "completed",
    failed: "failed",
    cancelled: "cancelled",
    interrupted: "interrupted",
  };
  const JOB_STATE = {
    queued: "queued",
    running: "running",
    cancelling: "running",
    succeeded: "completed",
    failed: "failed",
    cancelled: "cancelled",
    interrupted: "interrupted",
  };
  const JOB_TITLES = {
    repository_index: "Indexing project",
    memory_reindex: "Rebuilding memory index",
    document_index: "Reading documents",
    configured_test: "Running tests",
    self_check: "Self check",
  };

  function clip(value, n) {
    const s = String(value || "").replace(/\s+/g, " ").trim();
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }

  function workFromDeveloperTask(task) {
    const brief = task && task.payload ? task.payload.brief : "";
    const state = DEV_STATE[task.state] || "running";
    return {
      id: "developer:" + task.id,
      source: "developer",
      source_id: task.id,
      title: clip(brief || "Code proposal", 90),
      state: state,
      stages: [],
      created_at: task.created || task.created_at || null,
      updated_at: task.updated || task.updated_at || null,
      error: task.error ? { code: "developer_failed", message: clip(task.error, 300) } : null,
      evidence: [],
      recovery: [],
      review_id: task.state === "review" ? task.id : null,
      share: task.state === "pending_approval"
        ? { id: task.id, digest: task.digest, source: task.payload && task.payload.source }
        : null,
    };
  }

  function workFromJob(job) {
    const state = JOB_STATE[job.status] || "running";
    return {
      id: "job:" + job.id,
      source: "job",
      source_id: job.id,
      title: JOB_TITLES[job.job_type] || clip(String(job.job_type || "Background job").replace(/_/g, " "), 60),
      state: state,
      progress: typeof job.progress_percent === "number" ? job.progress_percent : null,
      stages: [],
      created_at: job.created_at || null,
      updated_at: job.updated_at || null,
      error: job.error_code ? { code: job.error_code, message: String(job.error_code).replace(/_/g, " ") } : null,
      evidence: [],
      recovery: state === "failed" || state === "interrupted"
        ? [{ capability: "work.retry", label: "Retry", params: { id: job.id } }]
        : [],
      review_id: null,
      share: null,
    };
  }

  function sortWork(items) {
    return items.slice().sort(function (a, b) {
      return String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || ""));
    });
  }

  // Fallback connection view built from /developer/status and the optional
  // provider check. Nothing here is marked verified.
  function connectionsFallback(developerStatus, providerCheck) {
    const lanes = [
      { id: "claude_api", label: "Claude", scope: "chat", state: "unknown", paid: true,
        detail: "Core does not report this connection yet." },
      { id: "openai_chatgpt_plan", label: "ChatGPT plan", scope: "chat", state: "unknown", paid: false,
        detail: "Core does not report this connection yet." },
      { id: "claude_code_cli", label: "Claude Code", scope: "developer", state: "unknown", paid: false,
        detail: developerStatus ? "Developer mode: " + clip(developerStatus.mode || "on", 40) : "Developer mode is off." },
      { id: "codex_cli", label: "Codex", scope: "developer", state: "unknown", paid: false,
        detail: developerStatus ? "Check sign-in to see status." : "Developer mode is off." },
      { id: "speech_stt", label: "Speech to text", scope: "speech", state: "not_connected", paid: null,
        detail: "No speech provider in this Core version." },
    ];
    if (providerCheck && typeof providerCheck === "object") {
      ["claude", "codex"].forEach(function (name) {
        const info = providerCheck[name] || (providerCheck.providers && providerCheck.providers[name]);
        if (!info || typeof info !== "object") return;
        const lane = lanes.find(function (l) { return l.id === (name === "claude" ? "claude_code_cli" : "codex_cli"); });
        const ok = info.available === true || info.signed_in === true || info.ok === true;
        lane.state = ok ? "connected" : "not_connected";
        lane.detail = ok ? "Signed in (checked just now)" : clip(info.reason || info.status || "Not signed in", 80);
      });
    }
    return { paid_api_allowed: null, lanes: lanes, fallback: true };
  }

  // --- client -----------------------------------------------------------------
  function createCoreClient(options) {
    const base = options.base || "";
    const token = options.token;
    const fetchImpl = options.fetch || root.fetch.bind(root);
    const native = token === "native" && root.pywebview && root.pywebview.api &&
      typeof root.pywebview.api.request === "function" ? root.pywebview.api : null;
    const onOnline = options.onOnline || function () {};

    function asBase64(value) {
      const bytes = value instanceof Uint8Array ? value : new Uint8Array(value);
      let data = "";
      for (let i = 0; i < bytes.length; i += 4096) {
        data += String.fromCharCode.apply(null, bytes.subarray(i, i + 4096));
      }
      return root.btoa(data);
    }

    function asBlob(value) {
      const binary = root.atob(value.base64);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
      return new Blob([bytes], { type: value.type || "application/octet-stream" });
    }
    let features = null;

    async function request(method, path, body, extra) {
      if (native) {
        try {
          const kind = extra && extra.raw ? extra.contentType || "application/octet-stream" : null;
          const value = kind === "audio/wav" ? asBase64(body) : body;
          const reply = await native.request(method, path, value === undefined ? null : value, kind);
          if (!reply || typeof reply.ok !== "boolean") throw new Error("Invalid desktop reply");
          onOnline(reply.status !== 503 && reply.status !== 0);
          if (reply.ok && extra && extra.blob && reply.data && reply.data.base64) {
            return { ok: true, status: reply.status, data: asBlob(reply.data), error: null };
          }
          return reply;
        } catch (_error) {
          onOnline(false);
          return { ok: false, status: 0, data: null, error: { code: "native_unavailable", message: "APRIL desktop is not reachable." } };
        }
      }
      const headers = { Authorization: "Bearer " + token };
      let payload;
      if (extra && extra.raw) {
        headers["Content-Type"] = extra.contentType || "application/octet-stream";
        payload = body;
      } else if (body !== undefined) {
        headers["Content-Type"] = "application/json";
        payload = JSON.stringify(body);
      }
      let res;
      try {
        res = await fetchImpl(base + path, { method: method, headers: headers, body: payload, cache: "no-store" });
      } catch (_err) {
        onOnline(false);
        return { ok: false, status: 0, data: null, error: errorFrom(0, null) };
      }
      onOnline(true);
      if (extra && extra.blob) {
        if (!res.ok) {
          const failure = await res.json().catch(function () { return null; });
          return { ok: false, status: res.status, data: null, error: errorFrom(res.status, failure) };
        }
        return { ok: true, status: res.status, data: await res.blob(), error: null };
      }
      let data = null;
      const textBody = await res.text().catch(function () { return ""; });
      if (textBody) {
        try { data = JSON.parse(textBody); } catch (_err) { data = null; }
      }
      if (!res.ok) return { ok: false, status: res.status, data: data, error: errorFrom(res.status, data) };
      return { ok: true, status: res.status, data: data, error: null };
    }

    // Streams SSE from Core. onEvent receives parsed events; resolves when done.
    async function stream(path, body, onEvent, signal) {
      if (native) {
        let streamId = null;
        let interrupted = false;
        const abort = function () {
          interrupted = true;
          if (streamId) native.stream_cancel(streamId).catch(function () {});
        };
        if (signal && signal.aborted) return { ok: true, status: 499, aborted: true };
        if (signal) signal.addEventListener("abort", abort, { once: true });
        try {
          const started = await native.stream_start(path, body);
          if (!started.ok) return { ok: false, status: started.status || 503, error: started.error };
          streamId = started.id;
          if (interrupted) abort();
          for (;;) {
            if (interrupted) return { ok: true, status: 499, aborted: true };
            const batch = await native.stream_next(streamId);
            if (interrupted) return { ok: true, status: 499, aborted: true };
            (batch.events || []).forEach(onEvent);
            if (batch.done) break;
          }
          onOnline(true);
          return { ok: true, status: 200 };
        } catch (_error) {
          onOnline(false);
          return { ok: false, status: 0, error: { code: "native_stream_failed", message: "APRIL desktop chat is unavailable." } };
        } finally {
          if (signal) signal.removeEventListener("abort", abort);
        }
      }
      let res;
      const isGet = body === null;
      const headers = { Authorization: "Bearer " + token, Accept: "text/event-stream" };
      if (!isGet) headers["Content-Type"] = "application/json";
      try {
        res = await fetchImpl(base + path, {
          method: isGet ? "GET" : "POST",
          headers: headers,
          body: isGet ? undefined : JSON.stringify(body),
          signal: signal,
          cache: "no-store",
        });
      } catch (err) {
        if (err && err.name === "AbortError") return { ok: true, status: 499, aborted: true };
        onOnline(false);
        return { ok: false, status: 0, error: errorFrom(0, null) };
      }
      onOnline(true);
      if (!res.ok || !res.body) {
        const data = await res.json().catch(function () { return null; });
        return { ok: false, status: res.status, error: errorFrom(res.status, data) };
      }
      const parser = root.AprilEvents.createSseParser();
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      try {
        for (;;) {
          const chunk = await reader.read();
          if (chunk.done) break;
          parser.push(decoder.decode(chunk.value, { stream: true })).forEach(onEvent);
        }
      } catch (err) {
        if (err && err.name === "AbortError") return { ok: true, status: 499, aborted: true };
        return { ok: false, status: 0, error: errorFrom(0, null) };
      }
      return { ok: true, status: res.status };
    }

    async function loadFeatures() {
      const r = await request("GET", "/capabilities");
      features = r.ok && r.data ? root.AprilStore.normalizeFeatures(r.data.features) : root.AprilStore.defaultFeatures();
      return { features: features, capabilities: r.ok && r.data && Array.isArray(r.data.capabilities) ? r.data.capabilities : [] };
    }
    function has(flag) {
      return Boolean(features && features[flag]);
    }

    async function listWork() {
      if (has("work")) {
        const r = await request("GET", "/work?filter=recent&limit=50");
        return r.ok ? sortWork((r.data && r.data.items) || []) : null;
      }
      const [dev, jobs] = await Promise.all([
        request("GET", "/developer/tasks"),
        request("GET", "/jobs?limit=30"),
      ]);
      const items = [];
      if (dev.ok && dev.data && Array.isArray(dev.data.tasks)) dev.data.tasks.forEach(function (t) { items.push(workFromDeveloperTask(t)); });
      const jobList = jobs.ok && jobs.data ? jobs.data.jobs || jobs.data.items || [] : [];
      if (Array.isArray(jobList)) jobList.forEach(function (j) { items.push(workFromJob(j)); });
      if (!dev.ok && !jobs.ok) return null;
      return sortWork(items);
    }

    async function cancelWork(item) {
      if (has("work")) return request("POST", "/work/" + encodeURIComponent(item.id) + "/cancel", {});
      if (item.source === "developer") return request("POST", "/developer/cancel", { id: item.source_id });
      if (item.source === "job") return request("POST", "/jobs/" + encodeURIComponent(item.source_id) + "/cancel", {});
      return { ok: false, status: 0, error: { code: "unsupported", message: "This item cannot be cancelled here." } };
    }

    async function resumeWork(item) {
      if (has("work")) return request("POST", "/work/" + encodeURIComponent(item.id) + "/resume", {});
      if (item.source === "job") return request("POST", "/jobs/" + encodeURIComponent(item.source_id) + "/retry", {});
      return { ok: false, status: 0, error: { code: "unsupported", message: "Resume needs a newer April Core." } };
    }

    async function connections() {
      if (has("connections")) {
        const r = await request("GET", "/connections");
        return r.ok ? r.data : null;
      }
      const status = await request("GET", "/developer/status");
      return connectionsFallback(status.ok ? status.data : null, null);
    }

    async function checkDeveloperProviders() {
      const status = await request("GET", "/developer/status");
      const check = await request("POST", "/developer/providers", {});
      return connectionsFallback(status.ok ? status.data : null, check.ok ? check.data : null);
    }

    return {
      request: request,
      get: function (p) { return request("GET", p); },
      post: function (p, b) { return request("POST", p, b === undefined ? {} : b); },
      put: function (p, b) { return request("PUT", p, b); },
      patch: function (p, b) { return request("PATCH", p, b); },
      del: function (p) { return request("DELETE", p); },
      stream: stream,
      loadFeatures: loadFeatures,
      has: has,
      features: function () { return features; },
      listWork: listWork,
      cancelWork: cancelWork,
      resumeWork: resumeWork,
      connections: connections,
      checkDeveloperProviders: checkDeveloperProviders,
      transcribe: function (wavBytes) {
        return request("POST", "/voice/transcribe", wavBytes, { raw: true, contentType: "audio/wav" });
      },
      speak: function (text, voice) {
        // Raw JSON body, but the response is audio.
        return request("POST", "/voice/speak", JSON.stringify({ text: text, voice: voice || null }), {
          raw: true, contentType: "application/json", blob: true,
        });
      },
    };
  }

  const api = {
    errorFrom: errorFrom,
    workFromDeveloperTask: workFromDeveloperTask,
    workFromJob: workFromJob,
    sortWork: sortWork,
    connectionsFallback: connectionsFallback,
    createCoreClient: createCoreClient,
  };
  root.AprilCore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
