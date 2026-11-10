"""Wake lifecycle regressions: helper recovery, supervision and delivery.

No microphone, Speech framework or audio is used. Native recognition
behaviour is pinned as source contracts here and exercised on the owner's
Mac by ``APRILWakeHelper --self-test-policy`` (run by check_mac_bundle.py)
and by live spoken acceptance; this file does not claim a hardware pass.
"""

from __future__ import annotations

import io
import re
import threading
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest

from apps.desktop import voice_wake as voice_wake_module
from apps.desktop.airpods_auto_voice import AudioDevice, AudioSnapshot
from apps.desktop.diagnostics import STATES
from apps.desktop.silent_wake import QuietMacWake
from apps.desktop.voice_style import AprilVoiceStyle
from apps.desktop.voice_wake import DesktopVoiceWake

HELPER = (
    Path(__file__).resolve().parents[1] / "apps" / "desktop" / "APRILWakeHelper.swift"
).read_text(encoding="utf-8")
SPEAKER = AudioDevice(101, "built-in-speaker", "MacBook Speakers", "bltn")
BUILTIN_MIC = AudioDevice(102, "built-in-mic", "MacBook Microphone", "bltn")
BLUETOOTH = AudioDevice(71, "bluetooth-headphones", "Headphones", "blue")


def _function(name: str) -> str:
    """Return one Swift function body (up to the next declaration)."""
    start = HELPER.index(f"func {name}(")
    following = re.search(r"\n    (private )?func |\nprivate func ", HELPER[start + 1:])
    end = start + 1 + following.start() if following else len(HELPER)
    return HELPER[start:end]


class Headphones:
    def __init__(self) -> None:
        self.active = False

    def status(self) -> dict[str, bool]:
        return {"active": self.active, "enabled": False, "mic_ready": False}


class Window:
    def __init__(self) -> None:
        self.shown = 0

    def show(self) -> None:
        self.shown += 1

    def restore(self) -> None:
        pass


def _appkit() -> ModuleType:
    module = ModuleType("AppKit")
    module.__spec__ = ModuleSpec("AppKit", loader=None)
    module.NSApp = SimpleNamespace(activateIgnoringOtherApps_=lambda _value: None)
    return module


def _immediate_foundation() -> ModuleType:
    module = ModuleType("Foundation")
    module.NSOperationQueue = SimpleNamespace(
        mainQueue=lambda: SimpleNamespace(addOperationWithBlock_=lambda block: block()),
    )
    return module


def _wake(tmp_path: Path, route: list[AudioSnapshot], **kwargs: object) -> DesktopVoiceWake:
    wake = DesktopVoiceWake(tmp_path, Headphones(), snapshot=lambda: route[0], **kwargs)
    wake._enabled = True
    wake._started = True
    return wake


# --- Native helper recognition-task contracts ---------------------------------


def test_routine_no_speech_endings_restart_promptly_without_backoff() -> None:
    """9c61ce2 regression: kAFAssistantErrorDomain 1110 was a 'failure'."""
    policy = _function("taskEnd")
    assert '("kAFAssistantErrorDomain", 1110)' in policy
    assert policy.index("1110") < policy.index("return .routine")
    handler = _function("handleTaskError")
    routine = handler[handler.index("case .routine:"):handler.index("case .serviceMissing:")]
    assert "restartTask(expected: current, after: routineRestartDelay(taskAge: taskAge))" in routine
    # Silence never emits RECOGNITION_ERROR (no misleading "failed" logs) and
    # never feeds the exponential backoff unless tasks die instantly.
    assert routine.index("restartTask") < routine.index('emit("RECOGNITION_ERROR")')
    assert "consecutiveTaskFailures" not in HELPER
    assert not re.search(r"\b(backoff|pow|min)\s*\(", routine)
    assert "min(30.0" in _function("recoverEngine")
    assert "min(30.0" in _function("audioConfigurationChanged")


def test_transient_errors_back_off_boundedly_and_keep_the_audio_engine() -> None:
    assert "return min(15.0, 0.5 * pow(2.0, Double(step - 1)))" in HELPER
    recover = _function("recoverRecognition")
    assert "transientRetryDelay(failures: transientFailures)" in recover
    assert "rebuildRecognizer: transientFailures >= 3" in recover
    assert "startEngine" not in recover
    assert "tearDownEngine" not in recover
    # The engine is (re)built only at startup and in engine recovery.
    starts = [m.start() for m in re.finditer(r"startEngine\(\)", HELPER)]
    owners = {
        name for name in ("startListening", "recoverEngine")
        if "startEngine()" in _function(name)
    }
    assert owners == {"startListening", "recoverEngine"}
    assert len(starts) == 3  # definition + two call sites


def test_stale_callbacks_and_timers_are_invalidated_before_cancel() -> None:
    end = _function("endCurrentTask")
    assert end.index("generation += 1") < end.index("oldTask?.cancel()")
    assert end.index("tapRequest = nil") < end.index("oldRequest?.endAudio()")
    assert "guard running, generation == current else { return }" in _function("handleCallback")
    assert "self.generation == expected" in _function("scheduleRenewal")
    assert "guard running, generation == expected else { return }" in _function("restartTask")
    # Exactly one task: a new one starts only when none exists or is pending.
    assert "guard running, task == nil, !taskStartPending, !engineRecoveryPending" in (
        _function("startRecognitionTask")
    )
    assert "guard running, !taskStartPending else { return }" in _function("scheduleTaskStart")


def test_renewal_never_cuts_a_wake_phrase_in_half() -> None:
    assert "private let renewalInterval: TimeInterval = 55" in HELPER
    renewal = _function("scheduleRenewal")
    assert "shouldDeferRenewal(sinceLastResult: sinceResult, deferrals: deferrals)" in renewal
    assert "asyncAfter(deadline: .now() + 42)" not in HELPER


def test_detection_starts_a_fresh_task_so_repeat_wakes_are_not_latched_out() -> None:
    handler = _function("handleCallback")
    detected = handler.index('emit("DETECTED|\\(wakePhrase)")')
    assert handler.index("restartTask(expected: current, after: 0.2)", detected) > detected
    # Strict matching is unchanged: exact phrase or utterance-boundary segments.
    assert "if command == \"hey april\" { return \"hey_april\" }" in HELPER
    assert "let requiredPause: TimeInterval = 0.65" in HELPER
    assert "let minimumConfidence: Float = 0.35" in HELPER
    assert "next.requiresOnDeviceRecognition = true" in HELPER


def test_engine_configuration_changes_rebuild_capture_without_leaking_taps() -> None:
    assert "forName: .AVAudioEngineConfigurationChange, object: audio" in HELPER
    changed = _function("audioConfigurationChanged")
    assert changed.index("endCurrentTask()") < changed.index("tearDownEngine()")
    teardown = _function("tearDownEngine")
    assert "removeObserver(observer)" in teardown
    assert teardown.index("removeTap(onBus: 0)") < teardown.index("audio.stop()")
    assert "tearDownEngine()" in _function("startEngine").split("let audio")[0]
    assert "engineFailures >= engineRecoveryLimit" in _function("recoverEngine")
    # A silent capture stall is treated like a configuration change.
    assert "captureStallTimeout" in _function("checkHealth")


def test_helper_never_keeps_the_microphone_without_its_owner() -> None:
    assert "signal(SIGPIPE, SIG_IGN)" in HELPER
    assert "_exit(EXIT_SUCCESS)" in _function("emit")
    assert "if getppid() != parentProcess" in _function("checkHealth")
    assert "for value in [SIGTERM, SIGINT, SIGHUP]" in HELPER
    assert "listener.stopForExit()" in HELPER
    assert "withExtendedLifetime(listener)" in HELPER


def test_helper_emits_only_fixed_tokens() -> None:
    emitted = re.findall(r'emit\("([^"\\]*)', HELPER)
    allowed_prefixes = (
        "LISTENING", "STATE|", "DETECTED|", "DIAG|", "RECOGNITION_",
        "ERROR ", "STATUS ", "MATCHER_TESTS_", "POLICY_TESTS_", "PROFILE|", "LOCALE|", "LANGMODEL|",
        "DICTATION_RESULT|", "DICTATION_ERROR|", "DICTATION_STATE|", "BACKOFF|",
    )
    assert emitted
    assert all(token.startswith(allowed_prefixes) for token in emitted)
    # Recognized words never reach the pipe, in any token.
    assert not re.search(r"emit\([^\n]*\\\((text|spoken|segmentData|alternatives)\b", HELPER)
    assert HELPER.count('emit("DICTATION_RESULT|') == 1


def test_every_language_model_preparation_call_passes_phrases() -> None:
    matches = list(re.finditer(r"\bprepareWakeLanguageModel\s*\(", HELPER))
    calls = [match for match in matches if HELPER[match.start() - 5:match.start()] != "func "]
    assert len(calls) == 2
    for match in calls:
        depth = 1
        end = match.end()
        while depth and end < len(HELPER):
            if HELPER[end] == "(":
                depth += 1
            elif HELPER[end] == ")":
                depth -= 1
            end += 1
        assert depth == 0
        assert "phrases:" in HELPER[match.end():end - 1]


def test_policy_self_test_is_part_of_the_installed_bundle_probe() -> None:
    source = (Path(__file__).resolve().parents[1] / "scripts" / "check_mac_bundle.py").read_text()
    assert '"--self-test-policy"' in source
    assert '"POLICY_TESTS_OK"' in source
    assert 'arguments == ["--self-test-policy"]' in HELPER


# --- Python helper pipe -------------------------------------------------------


def test_lifecycle_states_are_tracked_and_logged_as_fixed_codes() -> None:
    for state in ("starting", "waiting_permission", "recognizing", "recovering", "interrupted"):
        assert state in STATES
    helper = SimpleNamespace(stdout=io.StringIO(
        "STATE|starting\nSTATE|waiting_permission\nLISTENING\nSTATE|recognizing\n"
        "STATE|recovering\nSTATE|hey april\nLISTENING\nLISTENING\n"
    ))
    wake = QuietMacWake(lambda _: None)
    wake._session, wake._active = 1, True
    wake._state = "starting"  # as set by start() before the first token
    with patch("apps.desktop.silent_wake.event") as log:
        wake._read_helper(helper, 1)
    states = [c.kwargs.get("state") for c in log.call_args_list if c.args == ("wake.listener",)]
    # Recognizing is speech activity: logged only in opt-in diagnostics.
    # Repeated LISTENING tokens are logged once per transition.
    assert states == ["waiting_permission", "listening", "recovering", "listening"]
    assert not any("hey april" in str(call).lower() for call in log.call_args_list)


def test_listening_is_reported_only_while_a_task_consumes_audio() -> None:
    wake = QuietMacWake(lambda _: None)
    wake._session, wake._active = 1, True
    observed: list[bool] = []
    tokens = (
        "LISTENING\n", "STATE|recognizing\n", "STATE|recovering\n",
        "LISTENING\n", "STATE|interrupted\n",
    )

    def stream():  # resumes only after the reader handled the previous line
        for token in tokens:
            yield token
            observed.append(wake.listening)

    with patch("apps.desktop.silent_wake.event"):
        wake._read_helper(SimpleNamespace(stdout=stream()), 1)
    assert observed == [True, True, False, True, False]


@pytest.mark.parametrize(
    ("output", "recoverable"),
    [
        ("LISTENING\n", True),  # crash / SIGPIPE / killed
        ("ERROR microphone_unavailable\n", True),  # route or sleep hand-off
        ("ERROR speech_permission_denied\n", False),
        ("ERROR microphone_permission_denied\n", False),
        ("ERROR on_device_speech_unavailable\n", False),
    ],
)
def test_helper_termination_reports_whether_a_restart_is_safe(
    output: str, recoverable: bool,
) -> None:
    exits: list[bool] = []
    done = threading.Event()

    def on_exit(value: bool) -> None:
        exits.append(value)
        done.set()

    wake = QuietMacWake(lambda _: None, on_exit=on_exit)
    wake._session, wake._active = 1, True
    with patch("apps.desktop.silent_wake.event"):
        wake._read_helper(SimpleNamespace(stdout=io.StringIO(output)), 1)
    assert done.wait(2)
    assert exits == [recoverable]
    assert wake._blocked is (not recoverable)
    assert not wake.listening
    assert wake.state == "failed"


def test_intentional_stop_and_app_restart_ignore_the_old_helper() -> None:
    exits: list[bool] = []
    commands: list[str] = []
    wake = QuietMacWake(commands.append, on_exit=exits.append)
    wake._session = 1
    wake.stop()  # session 2: a restart or quit happened
    with (
        patch.dict("sys.modules", {"Foundation": _immediate_foundation()}),
        patch("apps.desktop.silent_wake.event"),
    ):
        wake._read_helper(SimpleNamespace(stdout=io.StringIO("DETECTED|hey_april\n")), 1)
    assert commands == []
    assert exits == []
    assert wake.state == "stopped"


# --- Supervision ---------------------------------------------------------------


def test_unexpected_helper_exit_is_restarted_with_bounded_backoff(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    delays: list[float] = []

    class Timer:
        def __init__(self, delay: float, function: object) -> None:
            delays.append(delay)
            self.function = function
            self.daemon = False

        def start(self) -> None:
            pass

        def cancel(self) -> None:
            pass

    with (
        patch.object(voice_wake_module.threading, "Timer", Timer),
        patch("apps.desktop.voice_wake.event"),
        patch.object(wake, "_schedule_listening") as schedule,
    ):
        for _ in range(8):
            wake._helper_exited(True)
            assert wake._helper_restart_timer is not None
            wake._helper_restart_timer.function()  # timer fires
        assert schedule.call_count == 8
        # Permission/asset failures wait for the owner instead of spinning.
        wake._helper_exited(False)
        wake._enabled = False
        wake._helper_exited(True)
    assert delays == [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0]


def test_helper_that_listened_stably_resets_restart_backoff(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    wake._helper_restarts = 5
    wake._listening_since = voice_wake_module.time.monotonic() - 120
    with patch("apps.desktop.voice_wake.event"), patch.object(wake, "_schedule_listening"):
        wake._helper_exited(True)
    assert wake._helper_restarts == 1
    wake._cancel_timers()


def test_supervised_restart_replaces_a_dead_helper(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    wake._quiet.last_error = "quiet_wake_interrupted"
    with (
        patch("apps.desktop.voice_wake.quiet_wake_available", return_value=True),
        patch("apps.desktop.voice_wake.event"),
        patch.object(wake._quiet, "stop") as stop,
        patch.object(wake._quiet, "start", return_value=True) as start,
        patch.object(wake, "_schedule_listening", side_effect=wake._apply_listening),
    ):
        wake._supervised_restart()
    stop.assert_called_once()  # stale helper/process state released first
    start.assert_called_once()
    assert wake._quiet.last_error == ""


# --- Audio routes ---------------------------------------------------------------


def test_one_flaky_coreaudio_poll_does_not_kill_a_running_listener(tmp_path: Path) -> None:
    good = AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)
    dead = AudioSnapshot(
        (SPEAKER, AudioDevice(102, BUILTIN_MIC.uid, BUILTIN_MIC.name, "bltn", False)),
        SPEAKER.uid, BUILTIN_MIC.uid,
    )
    route = [dead]
    wake = _wake(tmp_path, route)
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    with (
        patch("apps.desktop.voice_wake.event"),
        patch.object(wake, "_stop_recognizer") as stop,
        patch.object(voice_wake_module.threading, "Timer") as timer,
    ):
        wake._apply_listening()
        stop.assert_not_called()  # within grace
        timer.assert_called_once()
        wake._route_grace_until = voice_wake_module.time.monotonic() - 1
        wake._apply_listening()
        stop.assert_called_once()  # persistent failure still fails closed
    route[0] = good
    with patch("apps.desktop.voice_wake.event"):
        assert wake._wake_output_device() == SPEAKER


def test_bluetooth_route_change_stops_wake_immediately(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC, BLUETOOTH), BLUETOOTH.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    with (
        patch("apps.desktop.voice_wake.event") as log,
        patch.object(wake, "_stop_recognizer") as stop,
    ):
        wake._apply_listening()
    stop.assert_called_once()
    assert wake._route_grace_until == 0.0
    assert any(c.kwargs.get("state") == "stopped" for c in log.call_args_list)


def test_active_handsfree_session_stops_wake_without_grace(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    wake._airpods.active = True
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    with patch("apps.desktop.voice_wake.event"), patch.object(wake, "_stop_recognizer") as stop:
        wake._apply_listening()
    stop.assert_called_once()


# --- End-to-end delivery --------------------------------------------------------


def test_duplicate_detected_tokens_greet_exactly_once(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    spoken: list[list[str]] = []
    wake = _wake(tmp_path, route, speak=spoken.append, now=lambda: 100.0)
    window = Window()
    wake._window = window
    wake._quiet._session, wake._quiet._active = 1, True
    wake._quiet._on_exit = None  # EOF of the fake helper is not under test here
    helper = SimpleNamespace(stdout=io.StringIO("DETECTED|hey_april\nDETECTED|hey_april\n"))
    with (
        patch.dict("sys.modules", {
            "Foundation": _immediate_foundation(), "AppKit": _appkit(),
        }),
        patch.object(wake.voice_style, "cached_speech", return_value=("Moira", 154)),
        patch("apps.desktop.voice_wake.event") as log,
        patch("apps.desktop.silent_wake.event"),
    ):
        wake._quiet._read_helper(helper, 1)
    assert len(spoken) == 1
    assert window.shown == 1
    assert spoken[0][:3] == ["/usr/bin/say", "-v", "Moira"]
    assert spoken[0][-1] == "Welcome back sir"
    states = [c.kwargs.get("state") for c in log.call_args_list if c.args == ("wake.detected",)]
    assert states.count("success") == 1
    assert "rejected" in states


def test_both_phrases_reach_greeting_after_cooldown(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    spoken: list[list[str]] = []
    clock = [100.0]
    wake = _wake(tmp_path, route, speak=spoken.append, now=lambda: clock[0])
    wake._wake_phrases = ["hey april", "april wake up"]  # Explicitly opt in to legacy extra.
    wake._window = Window()
    with (
        patch.dict("sys.modules", {"AppKit": _appkit()}),
        patch.object(wake.voice_style, "cached_speech", return_value=("Moira", 154)),
        patch("apps.desktop.voice_wake.event"),
    ):
        assert wake.recognized("Hey April")
        clock[0] += 13
        assert wake.recognized("April wake up")
    assert len(spoken) == 2


def test_failed_startup_voice_scan_is_retried_instead_of_cached(tmp_path: Path) -> None:
    scans = [set(), {"moira", "samantha"}]
    profile = AprilVoiceStyle(
        tmp_path, voice_names=lambda: scans.pop(0) if scans else {"moira", "samantha"},
    )
    assert profile.prepare() == set()
    assert profile.voices_ready is False  # an empty scan is a failure, not "no voices"
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    spoken: list[list[str]] = []
    wake = _wake(tmp_path, route, speak=spoken.append, voice_style=profile)
    wake._window = Window()
    with (
        patch.dict("sys.modules", {"AppKit": _appkit()}),
        patch("apps.desktop.voice_wake.event"),
    ):
        assert wake.recognized("Hey April")
    assert spoken
    assert spoken[0][2] == "Moira"
    assert profile.voices_ready is True


# --- Review round 2 regressions ----------------------------------------------


def test_bluetooth_mid_connection_never_earns_route_grace(tmp_path: Path) -> None:
    """AirPods report 'not alive' while connecting; that must not keep the mic open."""
    connecting = AudioDevice(71, BLUETOOTH.uid, BLUETOOTH.name, "blue", None)
    # The default input flips while macOS hands it to the headset.
    switching_mic = AudioDevice(102, BUILTIN_MIC.uid, BUILTIN_MIC.name, "bltn", False)
    route = [AudioSnapshot((SPEAKER, switching_mic, connecting), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    with (
        patch("apps.desktop.voice_wake.event"),
        patch.object(wake, "_stop_recognizer") as stop,
        patch.object(voice_wake_module.threading, "Timer") as timer,
    ):
        wake._apply_listening()
    stop.assert_called_once()
    timer.assert_not_called()
    assert wake._last_route_reason == "audio_route_changed"


def test_coreaudio_exception_fails_closed_without_grace(tmp_path: Path) -> None:
    wake = DesktopVoiceWake(
        tmp_path, Headphones(),
        snapshot=lambda: (_ for _ in ()).throw(RuntimeError("private")),
    )
    wake._enabled = wake._started = True
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    with (
        patch("apps.desktop.voice_wake.event"),
        patch.object(wake, "_stop_recognizer") as stop,
    ):
        wake._apply_listening()
    stop.assert_called_once()


def test_stale_transient_reason_cannot_grant_grace_during_handsfree(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    wake._last_route_reason = "device_not_alive"  # left over from an earlier poll
    wake._airpods = SimpleNamespace(
        status=lambda: {"active": True, "enabled": True, "mic_ready": True},
        approved_wake_device=lambda _snapshot: None,
    )
    wake._headset_wake_fallback = True
    wake._recognizer = wake._quiet
    wake._recognizer_mode = "quiet"
    with (
        patch("apps.desktop.voice_wake.event"),
        patch.object(wake, "_stop_recognizer") as stop,
    ):
        wake._apply_listening()
    stop.assert_called_once()


def test_listening_bookkeeping_never_waits_on_the_owner_lock(tmp_path: Path) -> None:
    route = [AudioSnapshot((SPEAKER, BUILTIN_MIC), SPEAKER.uid, BUILTIN_MIC.uid)]
    wake = _wake(tmp_path, route)
    finished = threading.Event()
    with wake._lock, patch.object(wake, "_schedule_listening"):
        worker = threading.Thread(target=lambda: (wake._quiet_listening(), finished.set()))
        worker.start()
        assert finished.wait(1)  # did not block on _lock held by "main"
    worker.join()
    wake._stop_recognizer()
    assert wake._listening_since is None


def test_helper_escalates_persistent_failures_instead_of_spinning_forever() -> None:
    recover = _function("recoverRecognition")
    assert (
        'if transientFailures >= transientFailureLimit { fail("speech_service_unavailable") }'
        in recover
    )
    # A rebuilt engine must prove capture again and count toward the limit.
    assert "captureEverConfirmed = false" in _function("startEngine")
    assert "engineFailures = 0" in _function("taskReceivedAudio")
    assert "engineFailures = 0" not in _function("recoverEngine")
    health = _function("checkHealth")
    assert health.index("engineFailures += 1") < health.index("audioConfigurationChanged()")


def test_speech_service_exit_is_supervised_not_blocking() -> None:
    from apps.desktop.diagnostics import REASONS

    assert "speech_service_unavailable" in REASONS
    exits: list[bool] = []
    done = threading.Event()
    wake = QuietMacWake(lambda _: None, on_exit=lambda v: (exits.append(v), done.set()))
    wake._session, wake._active = 1, True
    with patch("apps.desktop.silent_wake.event"):
        wake._read_helper(
            SimpleNamespace(stdout=io.StringIO("ERROR speech_service_unavailable\n")), 1,
        )
    assert done.wait(2)
    assert exits == [True]
    assert wake.last_error == "speech_service_unavailable"


# --- Live log 2026-11-06: kLSRErrorDomain 3 within ~1 ms of every task ------


def test_rejected_request_settings_step_down_to_the_proven_781dc8d_request() -> None:
    handler = _function("handleTaskError")
    ladder = handler.index("let simpler = requestProfile.simpler")
    # Decided before ordinary backoff, only for an instant non-routine
    # rejection with nothing recognized, and without counting a failure.
    assert ladder < handler.index("switch disposition {")
    assert "disposition == .transient, taskAge < instantRejectionAge" in handler
    assert "lastResultUptime == 0, let simpler = requestProfile.simpler" in handler
    step = handler[ladder:handler.index("switch disposition {")]
    assert "restartTask(expected: current, after: 0.3)" in step
    assert "recoverRecognition" not in step
    # The final rung is exactly what 781dc8d sent: no hint, no strings.
    start = _function("startRecognitionTask")
    plain = start[start.index("case .plain:"):start.index("}", start.index("case .plain:"))]
    assert "taskHint" not in plain
    assert "contextualStrings" not in plain
    assert "next.requiresOnDeviceRecognition = true" in start  # never cloud
    assert "RequestProfile.plain.simpler != nil" in _function("policySelfTest")


def test_request_profile_is_logged_as_a_fixed_code() -> None:
    from apps.desktop.diagnostics import LiveDiagnostics

    helper = SimpleNamespace(stdout=io.StringIO(
        "PROFILE|contextual_search\nPROFILE|plain\nPROFILE|Hey April\n"
    ))
    wake = QuietMacWake(lambda _: None)
    wake._session, wake._active = 1, True
    with patch("apps.desktop.silent_wake.event") as log:
        wake._read_helper(helper, 1)
    profiles = [
        c.kwargs["request_profile"] for c in log.call_args_list
        if c.args == ("wake.recognition",) and "request_profile" in c.kwargs
    ]
    assert profiles == ["contextual_search", "plain"]
    fields = LiveDiagnostics._fields
    assert fields({"request_profile": "plain"}) == {"request_profile": "plain"}
    assert fields({"request_profile": "Hey April"}) == {}


def test_matcher_accepts_the_live_log_cases_and_stays_strict() -> None:
    """2026-11-06 12:19 log: phrase ~3.6 s into a quiet task, on partials."""
    # Slice explicitly: the matcher contains nested funcs.
    matcher = HELPER[
        HELPER.index("func utteranceBoundaryWakePhrase("):HELPER.index("func matchedWakePhrase(")
    ]
    assert "startGrace" not in matcher  # phrase may start any time after silence
    assert "hasBoundary = true" in matcher
    assert "guard confidence == 0 || confidence >= minimumConfidence" in matcher
    assert "hasBoundary = startTime - previousEnd >= requiredPause" in matcher
    live = HELPER[HELPER.index("func liveCaseSelfTest("):HELPER.index("// MARK: - Recognition lifecycle")]
    for case in ('segment("Hey", 3.6), segment("April", 3.9)', '["Hey April"]',
                 'segment("said", 3.2)', '["Haley", "Bailey"]'):
        assert case in live
    assert "&& liveCaseSelfTest()" in HELPER[
        HELPER.index("func matcherSelfTest("):HELPER.index("func liveCaseSelfTest(")
    ]


# --- Live log 12:27: phrase heard as a near miss ("hey a pill"-like) --------


def test_near_miss_wake_windows_are_bounded_and_self_tested() -> None:
    near = HELPER[HELPER.index("func nearestWakeWindow("):HELPER.index("func matchedWakePhrase(")]
    assert '("hey_april", "heyapril", 2)' in near
    assert '("april_wake_up", "aprilwakeup", 2)' in near
    assert "candidate.first == target.letters.first" in near  # same first sound
    assert "guard startTime - previousEnd >= requiredPause else { continue }" in near
    assert "start..<min(segments.count, start + 4)" in near  # at most 4 words
    assert "segment.confidence != 0 && segment.confidence < minimumConfidence" in near
    assert "?? nearestWakeWindow(segments).phrase" in HELPER
    live = HELPER[HELPER.index("func liveCaseSelfTest("):HELPER.index("// MARK: - Recognition lifecycle")]
    for positive in ('near(["Hey", "a", "pill"]) != "hey_april"', 'near(["Hey", "Abril"])'):
        assert positive in live
    for negative in ('near(["Hey", "apple"]) != nil', 'near(["Hey", "a", "bill"]) != nil',
                     'near(["I", "said", "hey", "a", "pill"]) != nil'):
        assert negative in live


def test_wake_distance_and_locale_are_logged_as_bounded_codes() -> None:
    from apps.desktop.diagnostics import LiveDiagnostics
    from apps.desktop.silent_wake import _parse_diagnostic_message

    base = "DIAG|partial|wake_token_only|3|4|12648|4|5|1|0|0|none|none|0"
    assert _parse_diagnostic_message(base)["wake_distance"] == 20  # older helper
    assert _parse_diagnostic_message(base + "|2")["wake_distance"] == 2
    assert _parse_diagnostic_message(base + "|21") is None
    assert _parse_diagnostic_message(base + "|hey april") is None
    helper = SimpleNamespace(stdout=io.StringIO("LOCALE|en_GB\nLOCALE|xx_EVIL\n"))
    wake = QuietMacWake(lambda _: None)
    wake._session, wake._active = 1, True
    with patch("apps.desktop.silent_wake.event") as log:
        wake._read_helper(helper, 1)
    locales = [c.kwargs["locale"] for c in log.call_args_list if "locale" in c.kwargs]
    assert locales == ["en_GB"]
    fields = LiveDiagnostics._fields
    assert fields({"wake_distance": 3, "locale": "en_IN"}) == {"wake_distance": 3, "locale": "en_IN"}
    assert fields({"wake_distance": 99, "locale": "hey april"}) == {}


# --- Live log 13:13: end-to-end wakes succeed; fast "heyapril" is misheard --


def test_wake_hints_bias_toward_april_in_both_deliveries() -> None:
    assert 'wakeContextualStrings = ["Hey April", "April wake up", "April", "Hey, April"]' in HELPER
    assert HELPER.count('next.contextualStrings = wakePhrases + ["APRIL"]') == 3


def test_transcript_probe_is_owner_run_terminal_only() -> None:
    probe = HELPER[HELPER.index("private final class TranscriptProbe"):HELPER.index("// A closed pipe")]
    # Shows words on the owner's own terminal, never to a file or APRIL's log.
    for forbidden in ("FileManager", "FileHandle", "write(", "live.log", "fopen", "emit(\"DIAG"):
        assert forbidden not in probe
    assert "request.requiresOnDeviceRecognition = true" in probe  # never cloud
    assert "asyncAfter(deadline: .now() + 20)" in probe  # time-boxed
    assert 'arguments.first == "--probe-transcripts"' in HELPER
    # APRIL itself only ever launches the transcript-free listener.
    source = (Path(__file__).resolve().parents[1] / "apps" / "desktop" / "silent_wake.py").read_text()
    assert "--probe" not in source
    assert 'arguments = [str(helper), "--listen"]' in source


# --- Probe 13:20 (en_GB): fast "Hey April" -> single word "Haber" ----------


def test_owner_alias_counts_only_as_a_whole_utterance() -> None:
    alias = HELPER[HELPER.index("func ownerAliasWakePhrase("):HELPER.index("func matchedWakePhrase(")]
    assert '"haber": "hey_april",' in HELPER
    assert "if index == 0 && segments.count <= 2 { return phrase }" in alias  # timing unknown
    assert "segment.timestamp - (previous.timestamp + previous.duration) >= requiredPause" in alias
    assert "next.timestamp - (segment.timestamp + segment.duration) >= requiredPause" in alias
    assert "?? ownerAliasWakePhrase(segments)" in HELPER
    live = HELPER[HELPER.index("func liveCaseSelfTest("):HELPER.index("// MARK: - Recognition lifecycle")]
    for case in ('segment("Haber", 0), segment("bro", 0)', 'near(["Haber", "is", "a", "chemist"]) != nil',
                 'near(["They", "said", "Haber"]) != nil', 'segment("well", 0), segment("Haber", 0)'):
        assert case in live


def test_probe_can_compare_supported_locales_only() -> None:
    assert 'arguments.first == "--probe-transcripts"' in HELPER
    assert "supportedWakeLocales.contains(arguments[1])" in HELPER
    assert "preferredWakeRecognizer(first: locale)" in HELPER


# --- Owner-approved Apple custom vocabulary (2026-11-06) ---------------------


def test_custom_vocabulary_is_fixed_on_device_and_falls_back_safely() -> None:
    section = HELPER[
        HELPER.index("// MARK: - Owner-approved custom vocabulary"):HELPER.index("/// Owner-run experiment")
    ]
    # Built only from fixed in-source strings; Apple filters unsupported phonemes.
    assert 'private let wakeCustomTerm = "Heyapril"' in section
    assert "SFCustomLanguageModelData.supportedPhonemes(locale: locale)" in section
    assert '"h eI b @ r",       // heard as "Haber" (en_GB)' in section
    assert "h eI b r @U" not in section  # never teach a real "hey bro"
    assert "prepareCustomLanguageModel(\n                for: asset, configuration: configuration" in section
    assert "clientIdentifier" not in section  # deprecated variant not used
    for forbidden in ("URLSession", "http", "AVAudio", "append("):
        assert forbidden not in section  # no network, no audio in the data
    assert "wake-language-model" in section and "posixPermissions: 0o700" in section
    start = _function("startRecognitionTask")
    assert "next.customizedLanguageModel = configuration" in start
    assert start.index("next.requiresOnDeviceRecognition = true") < start.index("customizedLanguageModel")
    handler = _function("handleTaskError")
    assert handler.index('emit("LANGMODEL|rejected|0")') < handler.index("let simpler = requestProfile.simpler")
    assert "languageModelEnabled = false" in handler
    assert '"heyapril": "hey_april"' in HELPER
    agents = (Path(__file__).resolve().parents[1] / "AGENTS.md").read_text()
    assert "Owner-approved exception (2026-11-06)" in agents


def test_custom_vocabulary_state_is_logged_as_fixed_codes() -> None:
    helper = SimpleNamespace(stdout=io.StringIO(
        "LANGMODEL|preparing|0\nLANGMODEL|ready|5\nLANGMODEL|rejected|0\n"
        "LANGMODEL|Hey April|1\nLANGMODEL|ready|999\n"
    ))
    wake = QuietMacWake(lambda _: None)
    wake._session, wake._active = 1, True
    with patch("apps.desktop.silent_wake.event") as log:
        wake._read_helper(helper, 1)
    states = [
        (c.kwargs["language_model"], c.kwargs["count"])
        for c in log.call_args_list if "language_model" in c.kwargs
    ]
    assert states == [("preparing", 0), ("ready", 5), ("rejected", 0)]
    from apps.desktop.diagnostics import LiveDiagnostics

    assert LiveDiagnostics._fields({"language_model": "ready"}) == {"language_model": "ready"}
    assert LiveDiagnostics._fields({"language_model": "Hey April"}) == {}


def test_language_model_probe_is_owner_run_and_cleans_up() -> None:
    probe = HELPER[HELPER.index("func languageModelProbeVariant("):HELPER.index("// MARK: - Listener")]
    assert "defer { try? FileManager.default.removeItem(at: directory) }" in probe
    assert "FileManager.default.temporaryDirectory" in probe
    for forbidden in ("AVAudio", "installTap", "URLSession"):
        assert forbidden not in probe  # no microphone, no network
    for variant in ('"full"', '"phrases_only"', '"no_vocabulary"', '"ignores_cache"', '"client_identifier"'):
        assert variant in probe
    assert 'arguments == ["--probe-language-model"]' in HELPER
    source = (Path(__file__).resolve().parents[1] / "apps" / "desktop" / "silent_wake.py").read_text()
    assert "--probe" not in source
