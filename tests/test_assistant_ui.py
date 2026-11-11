"""Static safety checks for the assistant shell served at /desktop/.

The classic desktop keeps its own tests (test_desktop_*.py, now reading
apps/desktop/web/classic/). These checks pin the same security rules on the
new shell: in-memory token, no authenticated work before the token, no
untrusted HTML, approvals only through buttons, and no external assets.
"""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from april_common.settings import project_root

WEB = project_root() / "apps" / "desktop" / "web"
SHELL_JS = (
    "store.js",
    "events.js",
    "ui.js",
    "core_client.js",
    "voice.js",
    "cards.js",
    "panels.js",
    "assistant.js",
)


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def test_assistant_shell_behaviour_under_node() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available to run the JS behaviour tests")
    script = project_root() / "tests" / "js" / "assistant_shell.test.cjs"
    result = subprocess.run(
        [node, str(script)], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_mac_native_read_aloud_uses_local_bridge_not_hosted_tts() -> None:
    shell = _read("assistant.js")
    panels = _read("panels.js")
    assert 'api.mac_speak_reply(item.text.slice(0, 1200))' in shell
    assert "watchNativeSpeech(api, generation)" in shell
    assert "api.mac_stop_reply()" in shell
    assert '!speech.speak && !macSpeech' in panels
    assert 'config.roles && config.roles.everyday' in panels
    assert '"Voice uses your Everyday brain (APRIL Brain)."' in panels


def test_airpods_greeting_does_not_claim_handsfree_without_stt() -> None:
    shell = _read("assistant.js")
    assert "Voice uses Apple on-device dictation and macOS speech" in _read("panels.js")
    refresh = shell[shell.index("async function refreshHeadphones()") :]
    consent = refresh.index("!conversationSettings.microphone_consent")
    started = refresh.index("api.conversation_start()")
    assert consent < started
    assert 'reportNativeAction("handsfree", "handsfree_error")' in refresh


def test_index_loads_bridge_first_and_shell_last_without_token() -> None:
    html = _read("index.html")
    scripts = re.findall(r'<script src="([^"]+)"', html)
    assert scripts[0] == "token_bridge.js"
    assert scripts[-1] == "assistant.js"
    for name in SHELL_JS:
        assert name in scripts, name
    assert "token" not in html.lower().replace("token_bridge.js", "")


def test_no_external_assets() -> None:
    forbidden = ("http://", "https://", "//cdn", "googleapis", "@import", ".woff", "<img")
    for name in ("index.html", "assistant.css", "review.css", *SHELL_JS):
        text = _read(name).lower()
        for needle in forbidden:
            # The SVG namespace URI is an identifier, not a network fetch.
            cleaned = text.replace("http://www.w3.org/2000/svg", "")
            assert needle not in cleaned, f"{name} references {needle!r}"


def test_token_stays_in_memory() -> None:
    for name in SHELL_JS:
        text = _read(name)
        assert "sessionStorage" not in text, name
        assert "document.cookie" not in text, name
        for line in text.splitlines():
            if "console" in line:
                assert "TOKEN" not in line, name
                assert "token" not in line.lower(), name
    shell = _read("assistant.js")
    # The only storage write is the non-secret display-preference object.
    writes = re.findall(r"localStorage\.setItem\(([^,]+),", shell)
    assert writes == ["PREF_KEY"]
    assert 'const PREF_KEY = "april.prefs";' in shell
    pref_json = shell[shell.index("function setPref") : shell.index("function applyPrefs")]
    assert "TOKEN" not in pref_json


def test_no_authenticated_request_before_token() -> None:
    shell = _read("assistant.js")
    acquire = shell.index("await root.AprilDesktopAuth.acquireToken(root)")
    guard = shell.index("if (!TOKEN)")
    client = shell.index("root.AprilCore.createCoreClient(")
    polling = shell.index("startPolling();")
    assert shell.count("startPolling();") == 1
    assert acquire < guard < client < polling
    assert "return;" in shell[guard:client]
    # Controls bound before the token check never call Core without a client.
    bound = shell[shell.index("function bindStaticControls") : shell.index("// --- boot")]
    for line in bound.splitlines():
        if "P.open" in line:
            assert "if (core)" in line, line
    start = shell.index("  function open(target)")
    opener = shell[start : shell.index("  async function recover(")]
    assert "if (!core) return;" in opener


def test_no_untrusted_html_insertion() -> None:
    for name in SHELL_JS:
        text = _read(name)
        assert "innerHTML" not in text, name
        assert "insertAdjacentHTML" not in text, name
        assert "document.write" not in text, name
        assert "eval(" not in text, name


def test_approval_is_a_button_only() -> None:
    cards = _read("cards.js")
    assert '"/tools/approve", { approval_id: ap.id }' in cards
    # No other module approves, and the composer never sends approval phrases.
    for name in SHELL_JS:
        if name == "cards.js":
            continue
        assert "/tools/approve" not in _read(name), name
    assert "approve " not in _read("assistant.js").lower().replace("approve.", "")


def test_new_contracts_are_feature_gated() -> None:
    client = _read("core_client.js")
    shell = _read("assistant.js")
    assert 'has("work")' in client
    assert 'has("connections")' in client
    assert 'core.has("chat_origin")' in shell
    assert '"/voice/input"' in shell  # fallback keeps origin=voice on older Core
    assert 'core.has("events")' in shell


def test_native_voice_style_ui_offers_original_friday_inspired_preset() -> None:
    panels = _read("panels.js")
    shell = _read("assistant.js")
    assert 'native.voice_style_status()' in panels
    assert 'native.voice_style_configure(profile.value)' in panels
    assert "FRIDAY's calm, precise delivery" in panels
    assert "not a recording or clone" in panels
    assert '"april-voice-style": "voice_style"' in shell
    assert 'native.voice_style_delivery(voices.value, null)' in panels
    assert 'native.voice_style_delivery(null, Number(rate.value))' in panels
    assert 'native.voice_style_preview()' in panels
    assert '"Preview voice — no alert"' in panels
    assert '"Quiet wake — no floating command window or chime"' in panels
    assert 'native.voice_wake_configure(' in panels
    assert 'wakeMode.value' in panels
    assert '"april-wake-mode": "wake_update"' in shell
    assert 'native.voice_emotion_configure(' in panels
    assert '"april-emotion-mode": "voice_emotion"' in shell
    assert '"april-emotion-intensity": "voice_emotion"' in shell
    assert '"Emotional delivery"' in panels
    assert '"Expression strength"' in panels
    assert 'native.open_macos_voice_control_settings()' in panels
    assert "Play sound when command " in panels
    assert "set Overlay to None" in panels


def test_completed_assistant_reply_logging_is_single_opt_in_final_event() -> None:
    shell = _read("assistant.js")
    panels = _read("panels.js")
    assert 'let replyFinished = false;' in shell
    assert 'let replyFailed = false;' in shell
    assert 'if (evt && evt.event === "error")' in shell
    assert 'replyFailed = true;' in shell
    assert 'evt.event === "done" || evt.event === "final_answer"' in shell
    assert 'if (!res.ok || res.aborted)' in shell
    assert 'if (replyFinished && !replyFailed) recordFinishedReply(assistantId);' in shell
    assert 'item.status !== "done"' in shell
    assert 'x.id === messageId && x.role === "assistant"' in shell
    assert 'api.reply_logging_record(String(item.text).slice(0, 8001))' in shell
    assert 'native.reply_logging_status()' in panels
    assert 'native.reply_logging_configure(next)' in panels
    assert 'native.reply_logging_clear()' in panels
    assert 'title: "Save April\'s reply text to local logs?"' in panels
    assert 'title: "Clear previously logged April replies?"' in panels


def test_airpods_voice_settings_require_active_output_and_rescan() -> None:
    panels = _read("panels.js")
    assert "ACTIVE Mac audio output" in panels
    assert "disabled: device.active_output !== true" in panels
    assert "Re-scan audio devices" in panels
    assert "const latest = await native.airpods_devices();" in panels
    assert "d.uid === selection.value && d.active_output === true" in panels
    assert 'result.error === "selected_airpods_not_active"' in panels
    assert 'state.reenroll_needed === true' in panels
    assert 'activeDevice.enrolled === false' in panels
    assert 'device.enrolled ? " — saved earlier (INACTIVE)"' in panels
    assert 'title: needsReenrollment ? "Replace the enrolled AirPods output?"' in panels
    assert 'greetButton.disabled = !currentDeviceEnrolled;' in panels
    assert "April will not switch its approved device automatically." in panels


def test_reduced_motion_and_hidden_orb_supported() -> None:
    css = _read("assistant.css")
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert ".app.orb-hidden .hero .orb { display: none; }" in css
    assert "color-mix(" not in css  # keep WebKit on older macOS rendering the workflow editor
