"use strict";

// UI primitives and pure presentation helpers for the assistant shell.
//
// Untrusted text (model output, file names, approval arguments) is only ever
// inserted with textContent or text nodes. No HTML string from the server or a
// model is ever parsed, in this file or anywhere in the shell.
(function (root) {
  // --- pure helpers ---------------------------------------------------------
  function basename(path) {
    const s = String(path || "");
    const parts = s.split(/[\\/]/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : s;
  }

  function shortId(value) {
    const s = String(value || "");
    return s.length > 12 ? s.slice(0, 6) + "…" + s.slice(-4) : s;
  }

  function timeOfDay(iso, now) {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    const ref = now || new Date();
    const hm = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const sameDay = d.toDateString() === ref.toDateString();
    if (sameDay) return hm;
    const tomorrow = new Date(ref.getTime() + 86400000);
    if (d.toDateString() === tomorrow.toDateString()) return "tomorrow " + hm;
    return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }) + " " + hm;
  }

  function relativeDay(iso, now) {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return "Earlier";
    const ref = now || new Date();
    const startOf = function (x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); };
    const days = Math.round((startOf(ref) - startOf(d)) / 86400000);
    if (days <= 0) return "Today";
    if (days === 1) return "Yesterday";
    if (days < 7) return "This week";
    return "Earlier";
  }

  const RISK_WORDS = {
    3: "Changes your code or files",
    4: "Acts on your Mac",
    5: "Acts outside your Mac",
  };

  // Plain-words description of an exact approval. Never drops the raw facts:
  // the Details disclosure always shows tool, approval ID and digest.
  function describeApproval(ap) {
    const a = (ap && ap.args) || {};
    const tool = String((ap && ap.tool) || "action");
    let title;
    const lines = [];
    switch (tool) {
      case "git_commit":
        title = "Commit changes in " + basename(a.repo_path || "this project");
        if (a.message) lines.push("Message: “" + String(a.message).slice(0, 200) + "”");
        break;
      case "write_file":
        title = "Write " + basename(a.path || "a file");
        if (a.path) lines.push("Path: " + String(a.path));
        break;
      case "patch_applier":
        title = "Apply a code patch to " + basename(a.repo_path || "this project");
        break;
      case "run_command":
        title = "Run a command";
        if (Array.isArray(a.argv)) lines.push(a.argv.map(String).join(" ").slice(0, 240));
        if (a.cwd) lines.push("In: " + basename(a.cwd));
        break;
      case "test_runner":
        title = "Run tests in " + basename(a.repo_path || "this project");
        if (Array.isArray(a.argv)) lines.push(a.argv.map(String).join(" ").slice(0, 240));
        break;
      case "open_app":
        title = "Open " + String(a.name || a.app || "an app");
        break;
      case "open_url":
        title = "Open a web page";
        if (a.url) lines.push(String(a.url).slice(0, 240));
        break;
      case "apply_log_cleanup":
        title = "Delete old log files";
        if (a.target) lines.push("Folder: " + String(a.target));
        break;
      case "git_push":
        title = "Push a branch to a remote";
        break;
      default:
        title = tool.replace(/_/g, " ").replace(/^\w/, function (c) { return c.toUpperCase(); });
    }
    const level = Number(ap && ap.permission_level);
    return {
      title: title,
      lines: lines,
      risk: RISK_WORDS[level] || (level ? "Level " + level + " action" : "Needs approval"),
      level: isNaN(level) ? null : level,
    };
  }

  // Minimal, safe Markdown subset -> block list. Rendering uses textContent.
  function parseMarkdown(src) {
    const lines = String(src || "").replace(/\r\n/g, "\n").split("\n");
    const blocks = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      const fence = line.match(/^```\s*([\w+-]*)\s*$/);
      if (fence) {
        const code = [];
        i += 1;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) { code.push(lines[i]); i += 1; }
        i += 1;
        blocks.push({ type: "code", lang: fence[1] || "", text: code.join("\n") });
        continue;
      }
      const heading = line.match(/^(#{1,4})\s+(.*)$/);
      if (heading) {
        blocks.push({ type: "heading", level: heading[1].length, text: heading[2] });
        i += 1;
        continue;
      }
      if (/^\s*([-*]|\d+[.)])\s+/.test(line)) {
        const ordered = /^\s*\d+[.)]\s+/.test(line);
        const items = [];
        while (i < lines.length && /^\s*([-*]|\d+[.)])\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*([-*]|\d+[.)])\s+/, ""));
          i += 1;
        }
        blocks.push({ type: ordered ? "ol" : "ul", items: items });
        continue;
      }
      if (!line.trim()) { i += 1; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^```/.test(lines[i]) && !/^#{1,4}\s/.test(lines[i]) &&
        !/^\s*([-*]|\d+[.)])\s+/.test(lines[i])) {
        para.push(lines[i]);
        i += 1;
      }
      blocks.push({ type: "p", text: para.join("\n") });
    }
    return blocks;
  }

  // Inline spans: `code`, **bold**. Everything else is plain text.
  function parseInline(text) {
    const out = [];
    const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
    let last = 0;
    let m;
    const s = String(text || "");
    while ((m = re.exec(s)) !== null) {
      if (m.index > last) out.push({ type: "text", text: s.slice(last, m.index) });
      const token = m[0];
      if (token.startsWith("`")) out.push({ type: "code", text: token.slice(1, -1) });
      else out.push({ type: "strong", text: token.slice(2, -2) });
      last = m.index + token.length;
    }
    if (last < s.length) out.push({ type: "text", text: s.slice(last) });
    return out;
  }

  // --- DOM helpers ----------------------------------------------------------
  function h(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        const value = attrs[key];
        if (value === null || value === undefined || value === false) return;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = value;
        else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
        else if (value === true) node.setAttribute(key, "");
        else node.setAttribute(key, String(value));
      });
    }
    (children || []).forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    });
    return node;
  }

  function button(label, onClick, opts) {
    const o = opts || {};
    const b = h("button", {
      type: "button",
      class: "btn" + (o.kind ? " btn-" + o.kind : ""),
      "aria-label": o.ariaLabel || null,
      title: o.title || null,
    }, [label]);
    b.addEventListener("click", async function (event) {
      if (b.disabled) return;
      b.disabled = true;
      try { await onClick(event); } finally { if (b.isConnected) b.disabled = false; }
    });
    return b;
  }

  function renderInlineInto(node, text) {
    parseInline(text).forEach(function (span) {
      if (span.type === "code") node.append(h("code", { text: span.text }));
      else if (span.type === "strong") node.append(h("strong", { text: span.text }));
      else node.append(document.createTextNode(span.text));
    });
    return node;
  }

  function renderMarkdown(text) {
    const frag = document.createDocumentFragment();
    parseMarkdown(text).forEach(function (block) {
      if (block.type === "code") {
        frag.append(h("pre", { class: "md-code" }, [h("code", { text: block.text })]));
      } else if (block.type === "heading") {
        frag.append(renderInlineInto(h("p", { class: "md-h md-h" + block.level }), block.text));
      } else if (block.type === "ul" || block.type === "ol") {
        const list = h(block.type);
        block.items.forEach(function (item) { list.append(renderInlineInto(h("li"), item)); });
        frag.append(list);
      } else {
        frag.append(renderInlineInto(h("p"), block.text));
      }
    });
    return frag;
  }

  function disclosure(summary, content) {
    const d = h("details", { class: "details" }, [h("summary", { text: summary })]);
    d.append(content);
    return d;
  }

  // Toasts replace the old banner. role=status is polite; errors use alert.
  function toast(message, kind) {
    const host = document.getElementById("toasts");
    if (!host) return;
    const node = h("div", { class: "toast" + (kind ? " toast-" + kind : ""), role: kind === "error" ? "alert" : "status" }, [message]);
    host.append(node);
    setTimeout(function () { node.classList.add("toast-out"); }, 3600);
    setTimeout(function () { node.remove(); }, 4000);
  }

  // Focus management for sheets and drawers.
  const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), summary, [tabindex]:not([tabindex='-1'])";
  function trapFocus(container, onEscape) {
    const previous = document.activeElement;
    function onKey(event) {
      if (event.key === "Escape") { event.preventDefault(); onEscape(); return; }
      if (event.key !== "Tab") return;
      const items = Array.prototype.filter.call(container.querySelectorAll(FOCUSABLE), function (el) {
        return el.offsetParent !== null;
      });
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
    container.addEventListener("keydown", onKey);
    return function release() {
      container.removeEventListener("keydown", onKey);
      if (previous && previous.focus && previous.isConnected) previous.focus();
    };
  }

  // In-app confirmation (replaces window.confirm). Resolves true/false.
  function confirmSheet(opts) {
    return new Promise(function (resolve) {
      const layer = h("div", { class: "modal-layer", role: "presentation" });
      const titleId = "confirm-title-" + Math.random().toString(16).slice(2);
      const dialog = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": titleId });
      let release = function () {};
      function close(value) { release(); layer.remove(); resolve(value); }
      dialog.append(
        h("h2", { id: titleId, class: "modal-title", text: opts.title }),
        opts.body ? h("p", { class: "modal-body", text: opts.body }) : null,
        opts.detail || null,
        h("div", { class: "modal-actions" }, [
          button(opts.cancel || "Cancel", function () { close(false); }, { kind: "quiet" }),
          button(opts.confirm || "Confirm", function () { close(true); }, { kind: opts.danger ? "danger" : "primary" }),
        ]),
      );
      layer.append(dialog);
      layer.addEventListener("click", function (event) { if (event.target === layer) close(false); });
      document.body.append(layer);
      release = trapFocus(dialog, function () { close(false); });
      const primary = dialog.querySelector(".modal-actions .btn:last-child");
      if (primary) primary.focus();
    });
  }

  function empty(text) {
    return h("p", { class: "empty", text: text });
  }

  const api = {
    basename: basename,
    shortId: shortId,
    timeOfDay: timeOfDay,
    relativeDay: relativeDay,
    describeApproval: describeApproval,
    parseMarkdown: parseMarkdown,
    parseInline: parseInline,
    h: h,
    button: button,
    renderMarkdown: renderMarkdown,
    disclosure: disclosure,
    toast: toast,
    trapFocus: trapFocus,
    confirmSheet: confirmSheet,
    empty: empty,
  };
  root.AprilUI = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
