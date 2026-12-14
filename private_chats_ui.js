/* Fixed application UI only. Passphrases are collected by native secure fields. */
(() => {
  const section = el("section", "private-chats");
  section.id = "private-chats";
  const controls = el("div", "section-row");
  const open = el("button", "", "Private chats");
  const create = el("button", "", "+ Private");
  const lock = el("button", "", "Lock now");
  open.id = "private-unlock";
  create.id = "private-new";
  lock.id = "private-lock";
  controls.append(open, create, lock);
  const note = el("p", "caption");
  note.id = "private-chat-note";
  const list = el("div", "private-chat-list");
  list.id = "private-history";
  section.append(controls, note, list);
  $("history").before(section);
  const style = document.createElement("style");
  style.textContent = ".private-chats{border-top:1px solid var(--line);padding-top:7px}.private-chats .section-row{flex-wrap:wrap;gap:2px}.private-chats button{padding:7px;font-size:12px}.private-chat-list{max-height:25vh;overflow:auto}.private-chats p{margin:5px 7px;line-height:1.45}.private-chat-list .chat-row button:first-child{font-size:13px}.private-chats[hidden]{display:none}";
  document.head.append(style);

  const move = el("button", "", "Lock chat");
  move.id = "move-conversation";
  move.hidden = true;
  $("chat-mode").before(move);

  let focusVersion = null;
  window.aprilMessageVersions = (controls, message) => {
    const links = message.versions;
    if (!links) return;
    const index = state.messages.indexOf(message);
    const button = (text, label, target) => {
      const control = el("button", "version-nav", text);
      control.setAttribute("aria-label", label);
      control.title = label;
      control.disabled = !target;
      control.onclick = () => {
        if (localBusy || state.busy || !target) return;
        focusVersion = {chat: target, index};
        select(target);
      };
      return control;
    };
    const count = el("span", "caption", links.index + " / " + links.total);
    count.title = "Edited message versions";
    const prev = button("‹", "Previous message version", links.previous);
    const next = button("›", "Next message version", links.next);
    controls.append(prev, count, next);
    if (focusVersion?.chat === current && focusVersion.index === index) {
      focusVersion = null;
      requestAnimationFrame(() => {
        if (controls.isConnected) {
          controls.scrollIntoView({block:"center"});
          (next.disabled ? prev : next).focus({preventScroll:true});
        }
      });
    }
  };

  let previousPrivate = false;
  let previousUnlocked = false;
  let previousGeneration;
  let privateEpoch = 0;
  let lastActivity = 0;
  let lastList = "";
  let purging = false;

  function purgePrivateUI(keepSelection) {
    if (purging) return;
    purging = true;
    const keep = keepSelection ? current : null;
    const selectedModel = model();
    // This clears the document editor, attachment chips, review dialogs,
    // rendered bodies and draft maps, and invalidates pending UI callbacks.
    clearAccountUI();
    current = keep;
    if (state.models.some(row => row.slug === selectedModel)) $("model").value = selectedModel;
    resetTurnTools();
    $("speak-auto").checked = false;
    $("experience").value = "chat";
    $("search").value = "";
    lastList = "";
    privateEpoch++;
    document.dispatchEvent(new Event("april:privacy-lock"));
    purging = false;
  }

  function restrictControls() {
    if (!state.private_chat) return;
    for (const id of ["share-chat", "connected-apps", "connector", "project-new", "preferences",
      "library", "work-board", "capture-screen", "workspace-folder", "project-knowledge", "schedules",
      "capabilities", "project-sharing", "voice-open", "speak-auto", "tool-execute", "tool-browser",
      "tool-images", "tool-desktop", "reminders"]) {
      const node = $(id);
      if (node) node.disabled = true;
    }
    $("chat-mode").textContent = "Private · encrypted · memory off";
    for (const option of $("experience").options) option.disabled = !["auto", "chat", "research"].includes(option.value);
    for (const button of $("messages").querySelectorAll(".reminder-add,.action-review,.git-review,.file-edit-review")) {
      button.disabled = true;
      button.title = "This shared capability is unavailable in private chats.";
    }
  }

  function paintPrivateChats() {
    const privacy = state.privacy || {};
    const isPrivate = !!state.private_chat;
    const unlocked = !!privacy.unlocked;
    const lostAccess = previousUnlocked && (!unlocked || previousGeneration !== privacy.generation);
    if ((previousPrivate !== isPrivate || lostAccess && previousPrivate) && !purging) {
      purgePrivateUI(!!current);
    }
    move.hidden = !state.connected || !current || !state.current_valid;
    move.disabled = localBusy || state.global_busy || state.busy;
    move.textContent = state.temporary ? "Save chat" : isPrivate ? "Move to history" : "Lock chat";
    move.title = state.temporary ? "Save this temporary conversation in regular history" :
      isPrivate ? "Remove vault protection and move this conversation to regular history" :
      "Move this conversation to the private vault and lock the vault";
    previousPrivate = isPrivate;
    previousUnlocked = unlocked;
    previousGeneration = privacy.generation;
    section.hidden = !state.connected;
    open.hidden = unlocked;
    open.textContent = privacy.configured ? "Unlock private chats" : "Set up private chats";
    open.disabled = localBusy;
    create.hidden = !unlocked;
    create.disabled = localBusy;
    lock.hidden = !unlocked;
    lock.disabled = false;
    note.textContent = unlocked
      ? "Encrypted while locked. Locks after 5 minutes of inactivity. " + (privacy.native_relock
          ? "Also locks when you switch apps or lock your Mac."
          : "Use Lock now when leaving APRIL; native session notifications are unavailable.")
      : "Existing chats stay unchanged unless you move them into the vault.";
    note.title = (privacy.note || "") + " " + (privacy.native_relock_note || "") +
      " Private chats still send submitted messages and attachments to your selected model. Copied or exported files are outside this protection. There is no passphrase recovery.";
    const key = JSON.stringify([unlocked, state.private_chats, current, localBusy, state.busy]);
    if (key !== lastList) {
      lastList = key;
      list.replaceChildren();
      for (const chat of unlocked ? state.private_chats || [] : []) {
        const row = el("div", "chat-row" + (current === chat.id ? " active" : ""));
        const title = el("button", "", chat.title);
        title.title = chat.title;
        title.onclick = () => select(chat.id);
        const rename = el("button", "tiny", "✎");
        rename.title = "Rename private chat";
        rename.disabled = localBusy || state.busy;
        rename.onclick = async () => {
          const epoch = privateEpoch;
          const name = await dialog("Rename private chat", "The title is stored in your encrypted vault.", chat.title);
          if (name !== null && epoch === privateEpoch) await action(() => api().rename_chat(chat.id, name));
        };
        const remove = el("button", "tiny", "×");
        remove.title = "Delete private chat";
        remove.disabled = localBusy || state.busy;
        remove.onclick = async () => {
          const epoch = privateEpoch;
          if (await dialog("Delete private chat?", "This removes this conversation from the encrypted vault.", null)
              && epoch === privateEpoch) await action(() => api().delete_chat(chat.id));
        };
        row.append(title, rename, remove);
        list.append(row);
      }
      if (unlocked && !(state.private_chats || []).length) list.append(el("p", "caption", "Create a new private conversation with + Private."));
    }
    if (!isPrivate) for (const option of $("experience").options) option.disabled = false;
    restrictControls();
  }

  move.onclick = async () => {
    const source = current, generation = accountGeneration;
    const operation = state.temporary ? "save" : state.private_chat ? "restore" : "lock";
    if (!source || localBusy || state.busy) return;
    if ($("input").value.trim() || (state.pending_files || []).length || state.pending_workspace) {
      uiError = "Finish or clear your draft and attachments before moving this chat.";
      paintControls();
      return;
    }
    if (!(await mayLeaveEditor()) || source !== current || generation !== accountGeneration) return;
    await action(async () => {
      const result = await api().move_conversation(source, operation);
      if (result?.value && source === current && generation === accountGeneration) {
        // Drop any open snapshots before painting a different privacy scope.
        purgePrivateUI(false);
        state.messages = [];
        state.private_chats = [];
        state.current_valid = false;
        state.private_chat = false;
        state.temporary = false;
        if (result.value.locked && state.privacy) state.privacy.unlocked = false;
        list.replaceChildren();
        current = result.value.chat || null;
      }
      return result;
    });
  };

  open.onclick = () => action(() => api().unlock_private_chats(), true);
  create.onclick = async () => {
    const id = await action(() => api().new_private_chat(), true);
    if (id) select(id);
  };
  window.aprilPrivateLocked = () => {
    if (state.private_chat) {
      purgePrivateUI(false);
      state.messages = [];
      state.current_valid = false;
      state.private_chat = false;
      paintMessages();
    }
    if (state.privacy) state.privacy.unlocked = false;
    state.private_chats = [];
    list.replaceChildren();
    lastList = "";
  };
  async function lockNow() {
    // Remove visible content immediately; the native lock revokes the session,
    // cancels its requests and closes the encrypted DB even if no poll follows.
    window.aprilPrivateLocked();
    try { await api().lock_private_chats(); } finally { await refreshState(); }
  }
  lock.onclick = lockNow;
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && state.privacy?.unlocked) lockNow();
  });
  for (const name of ["pointerdown", "keydown", "wheel", "input"]) {
    document.addEventListener(name, event => {
      if (!event.isTrusted || !state.privacy?.unlocked || Date.now() - lastActivity < 15000) return;
      lastActivity = Date.now();
      api().private_chat_activity().catch(() => {});
    }, {passive: true});
  }
  document.addEventListener("april:state", paintPrivateChats);
  new MutationObserver(restrictControls).observe($("messages"), {childList: true, subtree: true});
})();
