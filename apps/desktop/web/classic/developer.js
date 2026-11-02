"use strict";

// Local APRIL Developer preview. Uses the existing in-memory Desktop bearer
// token through api(). No provider, project data, or credentials in Web Storage.
window.AprilDeveloper = (function () {
  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  }

  function button(label, operation, className) {
    const result = node("button", label, className || "btn");
    result.type = "button";
    result.addEventListener("click", async () => {
      result.disabled = true;
      try {
        await operation();
      } catch (error) {
        window.alert(String(error.message || error));
      } finally {
        result.disabled = false;
      }
    });
    return result;
  }

  function label(text, type, name, value) {
    const item = node("label", text);
    const input = node(type);
    input.name = name;
    if (value !== undefined) input.value = value;
    input.required = true;
    if (type === "textarea") input.rows = 5;
    if (type === "input") input.type = "text";
    input.style.display = "block";
    input.style.width = "100%";
    input.style.marginTop = "8px";
    item.style.display = "block";
    item.style.marginBottom = "14px";
    item.append(input);
    return item;
  }

  function details(title, content) {
    const box = node("details");
    box.append(node("summary", title));
    const pre = node("pre", content);
    pre.style.whiteSpace = "pre-wrap";
    pre.style.overflowWrap = "anywhere";
    box.append(pre);
    return box;
  }

  async function render(root, api) {
    root.replaceChildren();
    root.append(node("h1", "APRIL Developer Mode", "screen-title"));
    root.append(node(
      "p",
      "Local, proposal-only preview. Claude plans and proposes frontend changes; " +
      "Codex proposes backend changes. APRIL never executes proposed code, pushes " +
      "to GitHub, modifies the original repository, or deploys it.",
      "screen-sub"
    ));
    const status = node("div", "Checking developer mode...", "card");
    root.append(status);
    try {
      const info = await api("GET", "/developer/status");
      status.textContent = "Local preview: " + info.mode +
        ". Tests: not run. Repository writes: disabled. Max four CLI calls per task.";
    } catch (_) {
      status.textContent =
        "Developer Mode is disabled. Start APRIL through the installed personal " +
        "preview or explicitly opt in with APRIL_DEVELOPER_ENABLED=1. " +
        "Cloud and remote developer commands remain disabled.";
      return;
    }

    const providerBox = node("section", undefined, "card");
    providerBox.append(node("h2", "Coding subscriptions", "panel-title"));
    providerBox.append(node("p", "Uses your official local Claude/Codex logins. " +
      "No paid API key fallback, and subscription limits still apply."));
    const providers = node("pre", "Not checked.");
    providerBox.append(button("Check provider sign-in", async () => {
      const result = await api("POST", "/developer/providers", {});
      providers.textContent = JSON.stringify(result, null, 2);
    }));
    providerBox.append(providers);
    root.append(providerBox);

    const create = node("section", undefined, "card");
    create.append(node("h2", "Create a development task", "panel-title"));
    const form = node("form");
    form.append(label("Git repository root on this Mac", "input", "repo", ""));
    form.append(label("Frontend-owned directory", "input", "frontend", "frontend"));
    form.append(label("Backend-owned directory", "input", "backend", "backend"));
    form.append(label("Website requirements and acceptance criteria", "textarea", "brief", ""));
    const submit = node("button", "Save request for source review", "btn");
    submit.type = "submit";
    form.append(submit);
    create.append(form);
    root.append(create);

    const tasksCard = node("section", undefined, "card");
    tasksCard.append(node("h2", "Review and task evidence", "panel-title"));
    const rows = node("div");
    let selectedReviewId = null;
    tasksCard.append(button("Refresh tasks", async () => refresh(), "btn secondary"));
    tasksCard.append(rows);
    root.append(tasksCard);

    async function refresh() {
      const result = await api("GET", "/developer/tasks");
      rows.replaceChildren();
      if (!result.tasks.length) {
        rows.append(node("p", "No development tasks yet."));
        return;
      }
      const reviews = result.tasks.filter(task => task.state === "review");
      if (!reviews.some(task => task.id === selectedReviewId)) {
        selectedReviewId = reviews.length ? reviews[0].id : null;
      }
      for (const task of result.tasks) {
        if (task.state === "review") {
          const review = node("article", undefined, "dev-r-task");
          if (task.id === selectedReviewId) {
            rows.append(review);
            await window.AprilCodeReview.mount(review, task, api);
          } else {
            review.classList.add("dev-r-collapsed");
            review.append(node("strong", "Proposal " + task.id.slice(0, 8)));
            review.append(node("span", task.payload.brief, "dev-r-collapsed-desc"));
            review.append(button("Inspect review", async () => {
              selectedReviewId = task.id;
              await refresh();
            }, "btn secondary"));
            rows.append(review);
          }
          continue;
        }
        const item = node("article", undefined, "list-item");
        item.append(node("h3", task.state.toUpperCase() + " — " + task.id.slice(0, 8)));
        item.append(node("p", task.payload.brief));
        const manifest = task.payload.source;
        item.append(node(
          "p", "Source snapshot: " + manifest.manifest.length + " tracked text files, " +
          manifest.bytes + " bytes, " + manifest.omitted + " omitted."
        ));
        if (task.events.length) {
          item.append(details(
            "Events", task.events.map((event) => event.event + ": " + event.detail).join("\n")
          ));
        }

        if (task.state === "pending_approval") {
          let loaded = false;
          const inspected = node("input");
          inspected.type = "checkbox";
          const acknowledgement = node("label", " I reviewed the source snapshot.");
          acknowledgement.prepend(inspected);
          const sourceReview = details("Inspect exact source to be shared", "Click to load.");
          sourceReview.addEventListener("toggle", async () => {
            if (!sourceReview.open || loaded) return;
            const full = await api("GET", "/developer/tasks/" + encodeURIComponent(task.id));
            if (full.digest !== task.digest) {
              sourceReview.querySelector("pre").textContent = "Digest changed. Refusing approval.";
              return;
            }
            sourceReview.querySelector("pre").textContent =
              JSON.stringify(full.payload, null, 2);
            loaded = true;
          });
          item.append(sourceReview, acknowledgement);
          item.append(button("Approve one-time CLI request", async () => {
            if (!loaded || !inspected.checked) {
              window.alert("Open and review the full source, then check the acknowledgement.");
              return;
            }
            const answer = window.confirm(
              "Share exactly this snapshot with Claude and Codex for up to four " +
              "subscription calls? No generated code will be executed or pushed."
            );
            if (!answer) return;
            await api("POST", "/developer/approve", {id: task.id, digest: task.digest});
            await refresh();
          }, "btn"));
        }
        if (task.state === "running" || task.state === "pending_approval") {
          item.append(button("Cancel", async () => {
            await api("POST", "/developer/cancel", {id: task.id});
            await refresh();
          }, "btn secondary"));
        }
        if (task.error) item.append(details("Failure details", task.error));
        rows.append(item);
      }
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      submit.disabled = true;
      try {
        const data = new FormData(form);
        await api("POST", "/developer/tasks", {
          repo: String(data.get("repo") || "").trim(),
          frontend: String(data.get("frontend") || "").trim(),
          backend: String(data.get("backend") || "").trim(),
          brief: String(data.get("brief") || "").trim()
        });
        await refresh();
      } catch (error) {
        window.alert(String(error.message || error));
      } finally {
        submit.disabled = false;
      }
    });
    await refresh();
  }

  return {render};
})();
