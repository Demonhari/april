/* Existing Linux host setup. The owner runs the saved program outside APRIL. */
(() => {
  "use strict";
  const setup = el("details", "section-card");
  setup.id = "infinity-setup";
  setup.innerHTML = `
    <summary>Set up a private worker on an existing Linux server</summary>
    <p class="caption">Use a dedicated account on a trusted host such as Project Infinity. Enter ssh://user@hostname above and select a chat model. The server needs Python 3.11+, venv, systemd user services and a verified SSH host key. Only the server needs to stay awake.</p>
    <button id="infinity-save">Save setup program</button>
    <p id="infinity-note" class="note" role="status"></p>
    <ol>
      <li>From a trusted, up-to-date APRIL Git checkout in Terminal, preview the upload with <code>python3 -I ~/Downloads/april-infinity.py</code>. Adjust the path if needed.</li>
      <li>Add <code>--install</code> to review and approve setup. Enter independent credentials only in the private terminal. Enable lingering for service after logout.</li>
      <li>Use Connect above with the same address and your worker key. Run the program with <code>--status</code> to check the service.</li>
    </ol>`;
  $("remote-work-endpoint").closest(".section-card").after(setup);
  $("infinity-save").onclick = async () => {
    const note = $("infinity-note");
    note.textContent = "";
    const saved = await action(() => api().export_infinity_setup($("remote-work-endpoint").value.trim(), model()));
    note.textContent = saved ? "Program saved. No server changes made." :
      (uiError || "Setup program was not saved.");
  };
})();
