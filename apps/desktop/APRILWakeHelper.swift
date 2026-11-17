import AVFoundation
import Foundation
import Speech

// MARK: - Output pipe

private let outputLock = NSLock()

/// Writes one fixed token line to APRIL. Tokens never contain transcripts.
/// If APRIL has gone away the pipe write fails; the helper then exits so it
/// can never keep the microphone open without an owner.
private func emit(_ value: String) {
    let bytes = Array((value + "\n").utf8)
    outputLock.lock()
    defer { outputLock.unlock() }
    var offset = 0
    while offset < bytes.count {
        let written = bytes.withUnsafeBytes { buffer -> Int in
            write(STDOUT_FILENO, buffer.baseAddress! + offset, buffer.count - offset)
        }
        if written > 0 {
            offset += written
        } else if written < 0 && errno == EINTR {
            continue
        } else {
            _exit(EXIT_SUCCESS)
        }
    }
}

private func fatal(_ code: String) -> Never {
    emit("ERROR \(code)")
    exit(EXIT_FAILURE)
}

private func uptime() -> TimeInterval {
    ProcessInfo.processInfo.systemUptime
}

// MARK: - Privacy-safe classification

private func normalized(_ value: String) -> String {
    let words = value.lowercased().split { !$0.isLetter && !$0.isNumber }
    return words.joined(separator: " ")
}

private func recognitionErrorCategory(_ error: Error) -> String {
    let failure = error as NSError
    switch (failure.domain, failure.code) {
    case ("kLSRErrorDomain", 102): return "assets_missing"
    case ("kLSRErrorDomain", 201): return "dictation_disabled"
    case ("kLSRErrorDomain", 300): return "recognizer_initialization_failed"
    case ("kLSRErrorDomain", 301), ("NSURLErrorDomain", -999): return "request_cancelled"
    case ("kAFAssistantErrorDomain", 216): return "request_cancelled"
    case ("kAFAssistantErrorDomain", 203): return "speech_service_failure"
    case ("kAFAssistantErrorDomain", 1100): return "task_already_active"
    case ("kAFAssistantErrorDomain", 1101): return "speech_service_invalidated"
    case ("kAFAssistantErrorDomain", 1107): return "speech_service_interrupted"
    case ("kAFAssistantErrorDomain", 1110): return "no_speech"
    case ("kAFAssistantErrorDomain", 1700): return "speech_not_authorized"
    case ("SFSpeechErrorDomain", _): return "speech_framework_error"
    case ("kAFAssistantErrorDomain", _): return "speech_service_other"
    case ("kLSRErrorDomain", _): return "recognizer_service_other"
    default: return "unknown_error"
    }
}

private func recognitionCategory(_ value: String) -> String {
    let words = normalized(value).split(separator: " ").map(String.init)
    if words.isEmpty { return "empty" }
    if words == ["hey", "april"] { return "exact_hey_april" }
    if words == ["april", "wake", "up"] { return "exact_april_wake_up" }
    let phrases = [["hey", "april"], ["april", "wake", "up"]]
    if phrases.contains(where: { phrase in
        words.count >= phrase.count
            && (0...(words.count - phrase.count)).contains { offset in
                Array(words[offset..<(offset + phrase.count)]) == phrase
            }
    }) {
        return "phrase_with_extra_words"
    }
    if phrases.contains(where: { phrase in
        words.count < phrase.count && Array(phrase.prefix(words.count)) == words
    }) {
        return "partial_phrase"
    }
    if words.contains("hey") || words.contains("april") || words.contains("wake") {
        return "wake_token_only"
    }
    return "other_speech"
}

// MARK: - Strict wake phrase matching (unchanged from the verified 781dc8d+ccf1d01 path)

private struct WakePhraseSegment {
    let text: String
    let alternatives: [String]
    let timestamp: TimeInterval
    let duration: TimeInterval
    let confidence: Float
}

private func utteranceBoundaryWakePhrase(_ segments: [WakePhraseSegment]) -> String? {
    let phrases: [(String, [String])] = [
        ("hey_april", ["hey", "april"]),
        ("april_wake_up", ["april", "wake", "up"]),
    ]
    let requiredPause: TimeInterval = 0.65
    let maximumPhraseDuration: TimeInterval = 3.0
    let minimumConfidence: Float = 0.35

    func forms(for segment: WakePhraseSegment) -> [[String]] {
        var seen = Set<[String]>()
        return ([segment.text] + segment.alternatives).compactMap { candidate in
            let words = normalized(candidate).split(separator: " ").map(String.init)
            guard !words.isEmpty, seen.insert(words).inserted else { return nil }
            return words
        }
    }

    for (phraseName, phrase) in phrases {
        for start in segments.indices {
            let startTime = segments[start].timestamp
            let hasBoundary: Bool
            if start == 0 {
                // Nothing was recognized earlier in this task, so whatever
                // preceded the first word was silence (or a task boundary).
                // The old `startTime <= 1.25` rule rejected the most natural
                // case: the owner speaking a few seconds into a quiet task.
                hasBoundary = true
            } else {
                let previousEnd = segments[start - 1].timestamp + segments[start - 1].duration
                hasBoundary = startTime - previousEnd >= requiredPause
            }
            guard hasBoundary else { continue }

            func matches(_ segmentIndex: Int, _ phraseIndex: Int, _ phraseEnd: TimeInterval) -> Bool {
                // Partial results report confidence 0 ("no score yet"); only
                // an actual low score rejects a segment.
                guard segmentIndex < segments.count else { return false }
                let confidence = segments[segmentIndex].confidence
                guard confidence == 0 || confidence >= minimumConfidence else { return false }
                let segment = segments[segmentIndex]
                let end = max(phraseEnd, segment.timestamp + max(segment.duration, 0.05))
                guard end - startTime <= maximumPhraseDuration else { return false }
                for form in forms(for: segment) {
                    guard phraseIndex + form.count <= phrase.count,
                          Array(phrase[phraseIndex..<(phraseIndex + form.count)]) == form else {
                        continue
                    }
                    let nextPhraseIndex = phraseIndex + form.count
                    if nextPhraseIndex == phrase.count { return true }
                    if matches(segmentIndex + 1, nextPhraseIndex, end) { return true }
                }
                return false
            }

            if matches(start, 0, startTime) { return phraseName }
        }
    }
    return nil
}

private func letters(_ value: String) -> String {
    String(value.lowercased().filter { $0.isLetter })
}

private func editDistance(_ a: String, _ b: String) -> Int {
    let x = Array(a), y = Array(b)
    if x.isEmpty { return y.count }
    if y.isEmpty { return x.count }
    var previous = Array(0...y.count)
    for i in 1...x.count {
        var current = [i] + Array(repeating: 0, count: y.count)
        for j in 1...y.count {
            let substitution = previous[j - 1] + (x[i - 1] == y[j - 1] ? 0 : 1)
            current[j] = min(previous[j] + 1, current[j - 1] + 1, substitution)
        }
        previous = current
    }
    return previous[y.count]
}

private struct NearestWakeWindow {
    let phrase: String?
    /// Smallest letter edit distance of any utterance-start window to a wake
    /// phrase (0 = exact, 20 = nothing close). A number, never words.
    let distance: Int
}

/// Owner live log 12:27: the phrase reached the on-device recognizer as a
/// 3-4 word utterance containing a wake word, but never as "hey april"
/// (e.g. "hey a pill" / "hey Abril"). Compare the spoken letters of each
/// utterance-start window with the phrase and allow a small edit distance.
/// Strictness kept: utterance boundary required, first letter must match,
/// at most 4 words within 3 s, and a real low confidence still rejects.
/// Accepted examples: "hey a pill" (2), "hey Abril" (1), "april wake op" (1).
/// Rejected examples: "hey apple" (3), "hey a bill" (3), "hailey" and any
/// near-phrase that follows other words without a pause.
private func nearestWakeWindow(_ segments: [WakePhraseSegment]) -> NearestWakeWindow {
    let targets: [(name: String, letters: String, allowed: Int)] = [
        ("hey_april", "heyapril", 2),
        ("april_wake_up", "aprilwakeup", 2),
    ]
    let requiredPause: TimeInterval = 0.65
    let maximumPhraseDuration: TimeInterval = 3.0
    let minimumConfidence: Float = 0.35
    var best = 20
    var matched: String?
    for start in segments.indices {
        let startTime = segments[start].timestamp
        if start > 0 {
            let previousEnd = segments[start - 1].timestamp + segments[start - 1].duration
            guard startTime - previousEnd >= requiredPause else { continue }
        }
        var candidates: [String] = [""]
        for index in start..<min(segments.count, start + 4) {
            let segment = segments[index]
            if segment.confidence != 0 && segment.confidence < minimumConfidence { break }
            if segment.timestamp + max(segment.duration, 0.05) - startTime > maximumPhraseDuration { break }
            var forms: [String] = []
            for candidate in [segment.text] + Array(segment.alternatives.prefix(3)) {
                let form = letters(candidate)
                if !form.isEmpty && !forms.contains(form) { forms.append(form) }
            }
            var next: [String] = []
            for prefix in candidates {
                for form in forms where prefix.count + form.count <= 14 {
                    next.append(prefix + form)
                }
            }
            candidates = Array(next.prefix(256))
            if candidates.isEmpty { break }
            for candidate in candidates {
                for target in targets {
                    guard abs(candidate.count - target.letters.count) <= 3 else { continue }
                    let distance = editDistance(candidate, target.letters)
                    best = min(best, distance)
                    if matched == nil, distance <= target.allowed,
                       candidate.first == target.letters.first {
                        matched = target.name
                    }
                }
            }
        }
    }
    return NearestWakeWindow(phrase: matched, distance: best)
}

/// Owner-specific transcriptions, from `--probe-transcripts` on the owner's
/// Intel Mac (2026-11-06, en_GB): a quickly spoken "Hey April" was returned
/// as the single word "Haber" in all three attempts. An alias only counts
/// when it is a complete utterance on its own: the first word of the task
/// or after a pause, and either the last word heard or followed by a pause.
/// "Haber is ..." or "... said haber" never match.
private let ownerWakeAliases: [String: String] = [
    "haber": "hey_april",
    // The owner-approved custom vocabulary term (see wakeLanguageModelData).
    "heyapril": "hey_april",
]

private func ownerAliasWakePhrase(_ segments: [WakePhraseSegment]) -> String? {
    let requiredPause: TimeInterval = 0.65
    let minimumConfidence: Float = 0.35
    // Probe 13:20: partial results report every word at 0.00 s until Apple
    // refines them, so pauses cannot be measured yet. Then only a short
    // utterance that starts with the alias counts ("Haber", "Haber bro").
    let timingKnown = segments.contains { $0.timestamp > 0 }
    for index in segments.indices {
        let segment = segments[index]
        guard let phrase = ownerWakeAliases[letters(segment.text)] else { continue }
        guard segment.confidence == 0 || segment.confidence >= minimumConfidence else { continue }
        if !timingKnown {
            if index == 0 && segments.count <= 2 { return phrase }
            continue
        }
        if index > 0 {
            let previous = segments[index - 1]
            guard segment.timestamp - (previous.timestamp + previous.duration) >= requiredPause else {
                continue
            }
        }
        if index + 1 < segments.count {
            let next = segments[index + 1]
            guard next.timestamp - (segment.timestamp + segment.duration) >= requiredPause else {
                continue
            }
        }
        return phrase
    }
    return nil
}

private func matchedWakePhrase(_ text: String, segments: [WakePhraseSegment]) -> String? {
    let command = normalized(text)
    if command == "hey april" { return "hey_april" }
    if command == "april wake up" { return "april_wake_up" }
    return utteranceBoundaryWakePhrase(segments)
        ?? ownerAliasWakePhrase(segments)
        ?? nearestWakeWindow(segments).phrase
}

private func matcherSelfTest() -> Bool {
    func segment(
        _ text: String, _ time: TimeInterval, _ duration: TimeInterval = 0.25,
        _ confidence: Float = 0.8, _ alternatives: [String] = []
    ) -> WakePhraseSegment {
        WakePhraseSegment(
            text: text, alternatives: alternatives, timestamp: time,
            duration: duration, confidence: confidence
        )
    }
    return utteranceBoundaryWakePhrase([
        segment("Hey", 0.1), segment("April", 0.42), segment("what", 0.9),
    ]) == "hey_april"
        && utteranceBoundaryWakePhrase([
            segment("April", 0.1), segment("wake", 0.42), segment("up", 0.72),
        ]) == "april_wake_up"
        && utteranceBoundaryWakePhrase([
            segment("Hey", 0.1), segment("a pill", 0.42, 0.35, 0.8, ["April"]),
        ]) == "hey_april"
        && utteranceBoundaryWakePhrase([
            segment("talking", 0.1), segment("Hey", 0.45), segment("April", 0.75),
        ]) == nil
        && utteranceBoundaryWakePhrase([segment("April", 0.2)]) == nil
        && liveCaseSelfTest()
}

/// Cases from the owner's 2026-11-06 live log: phrase spoken ~3.6 s into a
/// quiet task, on partial results (confidence 0), sometimes merged into a
/// single recognized word whose alternatives contain the phrase.
private func liveCaseSelfTest() -> Bool {
    func segment(
        _ text: String, _ time: TimeInterval, _ confidence: Float = 0,
        _ alternatives: [String] = []
    ) -> WakePhraseSegment {
        WakePhraseSegment(
            text: text, alternatives: alternatives, timestamp: time,
            duration: 0.3, confidence: confidence
        )
    }
    if utteranceBoundaryWakePhrase([segment("Hey", 3.6), segment("April", 3.9)]) != "hey_april" {
        return false
    }
    if utteranceBoundaryWakePhrase([segment("Haypril", 3.6, 0, ["Hey April"])]) != "hey_april" {
        return false
    }
    if utteranceBoundaryWakePhrase([
        segment("April", 5.0), segment("wake", 5.3), segment("up", 5.6),
    ]) != "april_wake_up" {
        return false
    }
    // Still strict: low scored words, mid-sentence phrases, partial phrases.
    if utteranceBoundaryWakePhrase([segment("Hey", 3.6, 0.1), segment("April", 3.9, 0.1)]) != nil {
        return false
    }
    if utteranceBoundaryWakePhrase([
        segment("I", 3.0), segment("said", 3.2), segment("hey", 3.5), segment("April", 3.8),
    ]) != nil {
        return false
    }
    if utteranceBoundaryWakePhrase([segment("Hailey", 3.6, 0, ["Haley", "Bailey"])]) != nil {
        return false
    }
    if utteranceBoundaryWakePhrase([segment("wake", 3.6), segment("up", 3.9)]) != nil {
        return false
    }
    // Near-miss transcriptions of the owner's phrase (12:27 log).
    func near(_ words: [String], start: TimeInterval = 3.6) -> String? {
        let parts = words.enumerated().map { segment($0.element, start + 0.3 * Double($0.offset)) }
        return matchedWakePhrase(words.joined(separator: " "), segments: parts)
    }
    if near(["Hey", "a", "pill"]) != "hey_april" { return false }
    if near(["Hey", "Abril"]) != "hey_april" { return false }
    if near(["April", "wake", "op"]) != "april_wake_up" { return false }
    if near(["Hey", "apple"]) != nil { return false }
    if near(["Hey", "a", "bill"]) != nil { return false }
    if near(["Hailey"]) != nil { return false }
    if near(["I", "said", "hey", "a", "pill"]) != nil { return false }
    if nearestWakeWindow([segment("Hey", 3.6), segment("April", 3.9)]).distance != 0 { return false }
    // Probe 13:20: fast "Hey April" -> "Haber". Partial results carry 0
    // timestamps, so a lone first word must still count.
    if matchedWakePhrase("Haber", segments: [segment("Haber", 0)]) != "hey_april" { return false }
    if ownerAliasWakePhrase([segment("Haber", 0), segment("bro", 0)]) != "hey_april" { return false }
    if ownerAliasWakePhrase([segment("Haber", 0), segment("is", 0), segment("a", 0)]) != nil {
        return false
    }
    if ownerAliasWakePhrase([segment("well", 0), segment("Haber", 0)]) != nil { return false }
    if matchedWakePhrase("Haber", segments: [segment("Haber", 11.52)]) != "hey_april" { return false }
    if near(["Haber", "is", "a", "chemist"]) != nil { return false }
    if near(["They", "said", "Haber"]) != nil { return false }
    if near(["Hey", "bro"]) != nil { return false }
    return nearestWakeWindow([segment("weather", 3.6)]).distance > 2
}

// MARK: - Recognition lifecycle policy (pure; covered by --self-test-policy)

/// How a recognition task ended. Apple does not document the
/// kAFAssistantErrorDomain/kLSRErrorDomain codes; these are the observed
/// meanings. Anything unknown is treated as a transient service problem.
private enum TaskEnd: Equatable {
    /// Routine: no speech in this task (1110) or our own cancellation
    /// (216/301/-999). Renew promptly. This is NOT a failure.
    case routine
    /// Speech service hiccup: retry with bounded backoff, keep the engine.
    case transient
    /// On-device assets missing (102) or Siri/Dictation disabled (201).
    case serviceMissing
}

private func taskEnd(domain: String, code: Int) -> TaskEnd {
    switch (domain, code) {
    case ("kAFAssistantErrorDomain", 1110),
         ("kAFAssistantErrorDomain", 216),
         ("kLSRErrorDomain", 301),
         ("NSURLErrorDomain", -999):
        return .routine
    case ("kLSRErrorDomain", 102), ("kLSRErrorDomain", 201):
        return .serviceMissing
    default:
        return .transient
    }
}

/// Routine endings (silence, final results) restart no sooner than this after
/// the task began, so a quiet room cannot become a tight restart loop. Other
/// restarts (renewal, post-detection, first transient retry) are one-off and
/// shorter, but each is bounded and cannot repeat faster than its trigger.
private let minimumTaskSpacing: TimeInterval = 1.5
/// A task that lived this long proves the service works; failures reset.
private let healthyTaskAge: TimeInterval = 10
/// Renew long tasks so the cumulative transcript stays short.
private let renewalInterval: TimeInterval = 55
/// Never renew while words are still arriving; this is what used to cut
/// "Hey April" in half at the fixed 42 s boundary.
private let renewalSpeechGuard: TimeInterval = 1.5
private let maximumRenewalDeferrals = 6
private let serviceMissingLimit = 3
private let shortRoutineEndingLimit = 3
private let initialCaptureTimeout: TimeInterval = 7
private let captureStallTimeout: TimeInterval = 5
private let engineRecoveryLimit = 6
private let detectionCooldown: TimeInterval = 2
/// Consecutive transient failures before the helper exits so APRIL's
/// supervisor restarts it with a fresh connection to the speech service
/// (about a minute of retries). Not a permanent block.
private let transientFailureLimit = 8

/// Recognition-request settings, richest first. Owner live log (2026-11-06):
/// with `taskHint = .search` + `contextualStrings` (added in ccf1d01) every
/// on-device task on the Intel Mac was rejected about 1 ms after creation
/// with kLSRErrorDomain code 3, before any audio reached it. 781dc8d, the
/// only build that ever detected "Hey April", used neither (`plain`).
/// A request rejected before any audio or result steps down once and the
/// helper stays on the simpler settings for the rest of its life.
private enum RequestProfile: Int {
    case contextualSearch = 0
    case contextual = 1
    case plain = 2

    var name: String {
        switch self {
        case .contextualSearch: return "contextual_search"
        case .contextual: return "contextual"
        case .plain: return "plain"
        }
    }

    var simpler: RequestProfile? { RequestProfile(rawValue: rawValue + 1) }
}

/// A non-routine error this soon after task creation is a rejection of the
/// request settings, not a speech-service outage.
private let instantRejectionAge: TimeInterval = 0.5

private func transientRetryDelay(failures: Int) -> TimeInterval {
    let step = max(1, min(failures, 6))
    return min(15.0, 0.5 * pow(2.0, Double(step - 1)))
}

private func routineRestartDelay(taskAge: TimeInterval) -> TimeInterval {
    max(0.2, minimumTaskSpacing - taskAge)
}

private func shouldDeferRenewal(sinceLastResult: TimeInterval, deferrals: Int) -> Bool {
    sinceLastResult < renewalSpeechGuard && deferrals < maximumRenewalDeferrals
}

private func policySelfTest() -> Bool {
    if taskEnd(domain: "kAFAssistantErrorDomain", code: 1110) != .routine { return false }
    if taskEnd(domain: "kAFAssistantErrorDomain", code: 216) != .routine { return false }
    if taskEnd(domain: "kLSRErrorDomain", code: 301) != .routine { return false }
    if taskEnd(domain: "kLSRErrorDomain", code: 102) != .serviceMissing { return false }
    if taskEnd(domain: "kLSRErrorDomain", code: 201) != .serviceMissing { return false }
    if taskEnd(domain: "kAFAssistantErrorDomain", code: 1101) != .transient { return false }
    if taskEnd(domain: "kAFAssistantErrorDomain", code: 1100) != .transient { return false }
    if taskEnd(domain: "SFSpeechErrorDomain", code: 0) != .transient { return false }
    if transientRetryDelay(failures: 1) != 0.5 { return false }
    if transientRetryDelay(failures: 4) != 4.0 { return false }
    if transientRetryDelay(failures: 500) != 15.0 { return false }
    if routineRestartDelay(taskAge: 0.1) < 1.3 { return false }
    if routineRestartDelay(taskAge: 30) != 0.2 { return false }
    if !shouldDeferRenewal(sinceLastResult: 0.4, deferrals: 0) { return false }
    if shouldDeferRenewal(sinceLastResult: 0.4, deferrals: maximumRenewalDeferrals) { return false }
    if shouldDeferRenewal(sinceLastResult: 5, deferrals: 0) { return false }
    if renewalInterval <= 42 { return false }
    if RequestProfile.contextualSearch.simpler != .contextual { return false }
    if RequestProfile.contextual.simpler != .plain { return false }
    if RequestProfile.plain.simpler != nil { return false }
    return true
}

// MARK: - Owner-approved custom vocabulary (Apple Speech, macOS 14+)

/// Owner probes (2026-11-06) showed Apple's on-device recognizer hearing a
/// fast "Hey April" as "Haber", "Hey bro", "Hebbal" or "Hey pal", and
/// "April wake up" as "Wake up". Apple ignores custom pronunciations for
/// words it already knows ("April"), so a new single term "Heyapril" is
/// taught with the pronunciations the probes captured, and the wake phrases
/// are boosted. Built on this Mac by Apple's Speech framework from these
/// fixed strings only: no download, no audio, no user data, no APRIL-run
/// inference. Approved by the owner on 2026-11-06 (AGENTS.md exception).
private let wakeLanguageModelVersion = "1"
private let wakeCustomTerm = "Heyapril"
/// X-SAMPA, one pronunciation per string. Symbols a locale does not
/// support are filtered out with Apple's supportedPhonemes(locale:).
private let wakePronunciations = [
    "h eI eI p r @ l",  // hey april
    "h eI p r @ l",     // fast "hey-pril"
    "h eI p r I l",
    "h eI b @ r",       // heard as "Haber" (en_GB)
    "h eI b r @ l",
    "h E b @ l",        // heard as "Hebbal" (en_IN)
    "h eI p @ l",       // heard as "Hey pal" (en_IN)
]
private let wakePhraseCounts: [(String, Int)] = [
    ("Hey April", 1000),
    ("Heyapril", 1000),
    ("April wake up", 1000),
    ("April", 200),
]

@available(macOS 14.0, *)
private func wakeLanguageModelData(
    locale: Locale, phrases: [String] = ["hey april", "april wake up"]
) -> (data: SFCustomLanguageModelData, pronunciations: Int) {
    let modelTag = phrases.joined(separator: "_").utf8.reduce(UInt64(14695981039346656037)) {
        ($0 ^ UInt64($1)) &* 1099511628211
    }
    let data = SFCustomLanguageModelData(
        locale: locale, identifier: "local.april.assistant.wake",
        version: "\(wakeLanguageModelVersion)-\(String(modelTag, radix: 16))"
    )
    let supported = Set(SFCustomLanguageModelData.supportedPhonemes(locale: locale))
    let usable = wakePronunciations.filter { pronunciation in
        pronunciation.split(separator: " ").allSatisfy { supported.contains(String($0)) }
    }
    if !usable.isEmpty {
        data.insert(term: SFCustomLanguageModelData.CustomPronunciation(
            grapheme: wakeCustomTerm, phonemes: usable
        ))
    }
    for phrase in phrases {
        data.insert(phraseCount: SFCustomLanguageModelData.PhraseCount(phrase: phrase, count: 1000))
    }
    data.insert(phraseCount: SFCustomLanguageModelData.PhraseCount(phrase: "APRIL", count: 200))
    return (data, usable.count)
}

/// Exports the training data and asks Apple to compile it. Completion runs
/// on an arbitrary thread with (configuration or nil, usable pronunciations,
/// fixed state code "ready" | "failed").
@available(macOS 14.0, *)
private func prepareWakeLanguageModel(
    locale: Locale, phrases: [String],
    completion: @escaping (SFSpeechLanguageModel.Configuration?, Int, String, String?) -> Void
) {
    let built = wakeLanguageModelData(locale: locale, phrases: phrases)
    let directory: URL
    do {
        directory = try FileManager.default.url(
            for: .cachesDirectory, in: .userDomainMask, appropriateFor: nil, create: true
        ).appendingPathComponent("local.april.assistant.personal-preview/wake-language-model", isDirectory: true)
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true,
            attributes: [FileAttributeKey.posixPermissions: 0o700]
        )
    } catch {
        completion(nil, built.pronunciations, "failed", "assets_unavailable")
        return
    }
    let modelTag = phrases.joined(separator: "_").utf8.reduce(UInt64(14695981039346656037)) {
        ($0 ^ UInt64($1)) &* 1099511628211
    }
    let tag = "\(locale.identifier)-v\(wakeLanguageModelVersion)-\(String(modelTag, radix: 16))"
    let asset = directory.appendingPathComponent("wake-\(tag).bin")
    let configuration = SFSpeechLanguageModel.Configuration(
        languageModel: directory.appendingPathComponent("wake-\(tag).lm"),
        vocabulary: directory.appendingPathComponent("wake-\(tag).vocab")
    )
    let data = built.data
    let pronunciations = built.pronunciations
    Task {
        do {
            try await data.export(to: asset)
        } catch {
            completion(nil, pronunciations, "failed", "prepare_failed")
            return
        }
        do {
            try await SFSpeechLanguageModel.prepareCustomLanguageModel(
                for: asset, configuration: configuration
            )
            completion(configuration, pronunciations, "ready", nil)
        } catch {
            let errorCategory = recognitionErrorCategory(error)
            let reason = ["assets_missing", "dictation_disabled"].contains(errorCategory)
                ? "assets_unavailable" : "compile_failed"
            completion(nil, pronunciations, "failed", reason)
        }
    }
}

/// Owner-run experiment: `APRILWakeHelper --probe-language-model`.
/// 14:36 probe: prepareCustomLanguageModel failed with kLSRErrorDomain 400
/// ("Failed to initialize language model") on the owner's Intel Mac.
/// Tries the build several ways per locale, prints fixed results to the
/// launching terminal, deletes everything it wrote, and exits. No audio.
@available(macOS 14.0, *)
private func languageModelProbeVariant(_ variant: String, locale: Locale) async -> String {
    let data = SFCustomLanguageModelData(
        locale: locale, identifier: "local.april.assistant.wake.probe", version: "1"
    )
    let supported = Set(SFCustomLanguageModelData.supportedPhonemes(locale: locale))
    let usable = wakePronunciations.filter { pronunciation in
        pronunciation.split(separator: " ").allSatisfy { supported.contains(String($0)) }
    }
    if variant != "phrases_only" && !usable.isEmpty {
        data.insert(term: SFCustomLanguageModelData.CustomPronunciation(
            grapheme: wakeCustomTerm, phonemes: usable
        ))
    }
    for (phrase, count) in wakePhraseCounts {
        data.insert(phraseCount: SFCustomLanguageModelData.PhraseCount(phrase: phrase, count: count))
    }
    let directory = FileManager.default.temporaryDirectory
        .appendingPathComponent("april-lm-probe-\(locale.identifier)-\(variant)", isDirectory: true)
    defer { try? FileManager.default.removeItem(at: directory) }
    do {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    } catch {
        return "failed: cannot create temporary folder"
    }
    let asset = directory.appendingPathComponent("data.bin")
    let configuration = variant == "no_vocabulary"
        ? SFSpeechLanguageModel.Configuration(languageModel: directory.appendingPathComponent("model.lm"))
        : SFSpeechLanguageModel.Configuration(
            languageModel: directory.appendingPathComponent("model.lm"),
            vocabulary: directory.appendingPathComponent("model.vocab")
        )
    do {
        try await data.export(to: asset)
    } catch {
        let failure = error as NSError
        return "export failed \(failure.domain) \(failure.code)"
    }
    let failure: Error? = await withCheckedContinuation { continuation in
        let done: @Sendable ((any Error)?) -> Void = { continuation.resume(returning: $0) }
        switch variant {
        case "ignores_cache":
            SFSpeechLanguageModel.prepareCustomLanguageModel(
                for: asset, configuration: configuration, ignoresCache: true, completion: done
            )
        case "client_identifier":
            SFSpeechLanguageModel.prepareCustomLanguageModel(
                for: asset, clientIdentifier: "local.april.assistant.personal-preview",
                configuration: configuration, completion: done
            )
        default:
            SFSpeechLanguageModel.prepareCustomLanguageModel(
                for: asset, configuration: configuration, completion: done
            )
        }
    }
    if let failure {
        let error = failure as NSError
        return "failed \(error.domain) \(error.code)"
    }
    return "READY (\(usable.count) pronunciations usable)"
}

@available(macOS 14.0, *)
private func runLanguageModelProbe() {
    Task {
        for identifier in ["en_GB", "en_US"] {
            let locale = Locale(identifier: identifier)
            for variant in ["full", "phrases_only", "no_vocabulary", "ignores_cache", "client_identifier"] {
                let outcome = await languageModelProbeVariant(variant, locale: locale)
                print("LMPROBE \(identifier) \(variant): \(outcome)")
            }
        }
        print("LMPROBE finished")
        exit(EXIT_SUCCESS)
    }
}

// MARK: - Listener

/// Helper-side states. "disabled", "stopped" and "failed" are owned by
/// APRIL (no helper process, or the helper exited with an ERROR token).
private enum ListenerState: String {
    case starting
    case waitingPermission = "waiting_permission"
    case listening
    case recognizing
    case recovering
    case interrupted
}

/// One audio engine, one recognition task, one serial queue.
///
/// Every mutable property below `tapLock`'s group is owned by `queue`.
/// Speech callbacks and engine notifications hop onto `queue` before
/// touching state. The real-time audio tap only reads the active request
/// pointer under `tapLock`.
private final class WakeListener {
    private let queue = DispatchQueue(label: "local.april.wake.listener")
    private let diagnosticMode: Bool
    private let diagnosticDeadline: Date
    private let parentProcess = getppid()

    // Shared with the audio tap thread; guarded by tapLock.
    private let tapLock = NSLock()
    private var tapRequest: SFSpeechAudioBufferRecognitionRequest?
    private var tapGeneration = 0
    private var tapFedRequest = false
    private var lastBufferUptime: TimeInterval = 0
    private var captureEverConfirmed = false

    // Owned by queue.
    private var state: ListenerState = .starting
    private var running = false
    private var engine: AVAudioEngine?
    private var engineObserver: NSObjectProtocol?
    private var engineStartedUptime: TimeInterval = 0
    private var firstEngineStartUptime: TimeInterval = 0
    private var engineFailures = 0
    private var engineRecoveryPending = false
    private var recentConfigurationChanges: [TimeInterval] = []
    private var tapInstalled = false
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var generation = 0
    private var taskStartPending = false
    private var taskStartedUptime: TimeInterval = 0
    private var lastResultUptime: TimeInterval = 0
    private var callbackCount = 0
    private var recognitionResultReported = false
    private var nonExactReported = false
    private var wakePhraseLatched = false
    private var lastDetectionUptime = -Double.infinity
    private var transientFailures = 0
    private var requestProfile: RequestProfile = .contextualSearch
    /// SFSpeechLanguageModel.Configuration once Apple has compiled the
    /// custom vocabulary (stored untyped: the type needs macOS 14).
    private var languageModelConfiguration: NSObject?
    private var languageModelEnabled = true
    private var taskUsesLanguageModel = false
    private var serviceMissingFailures = 0
    private var shortRoutineEndings = 0
    private var watchdog: DispatchSourceTimer?

    // Dictation shares this listener's *one* AVAudioEngine, tap and stdout pipe.
    // The wake request is paused for the entire conversation; never print text.
    private struct DictationSession {
        let requestID: String
        let generation: Int
        let maxMilliseconds: Int
        let endpointSilenceMilliseconds: Int
        var partial: String
        var lastPartialAt: TimeInterval
    }
    private var wakePaused = false
    private var wakePhrases: [String] = defaultWakePhrases
    private var dictation: DictationSession?
    private var dictationRecognizer: SFSpeechRecognizer?
    private var languageModelPreparing = false
    private var languageModelNeedsRefresh = false

    /// The parent sends one JSON object per existing stdin line; never a new socket.
    func acceptCommand(_ line: String) {
        guard line.utf8.count <= 1024,
              let bytes = line.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              let command = object["command"] as? String else { return }
        queue.async { [weak self] in
            guard let self else { return }
            switch command {
            case "wake_pause":
                self.wakePaused = true
                self.endCurrentTask()
                self.transition(.interrupted)
            case "wake_resume":
                if let active = self.dictation { self.finishDictation(active.requestID, reason: "cancelled") }
                self.wakePaused = false
                self.scheduleTaskStart(after: 0.1)
            case "wake_phrases":
                guard let phrases = object["phrases"] as? [String],
                      (1...8).contains(phrases.count),
                      Set(phrases).count == phrases.count,
                      phrases.allSatisfy({ phrase in
                          let words = normalized(phrase).split(separator: " ")
                          return phrase == normalized(phrase) && phrase.count <= 40
                              && (2...5).contains(words.count) && words.contains("april")
                      }) else { return }
                self.wakePhrases = phrases
                self.languageModelConfiguration = nil
                self.languageModelEnabled = true
                if self.running { self.prepareConfiguredLanguageModel() }
                if !self.wakePaused, self.task != nil {
                    self.restartTask(expected: self.generation, after: 0.1)
                }
            case "dictate_start":
                guard let requestID = object["request_id"] as? String,
                      !requestID.isEmpty, requestID.count <= 12,
                      requestID.allSatisfy(\.isNumber) else { return }
                let locale = object["locale"] as? String ?? "en_GB"
                let maxMilliseconds = object["max_ms"] as? Int ?? 30_000
                let endpointMilliseconds = object["endpoint_silence_ms"] as? Int ?? 1_200
                self.startDictation(
                    requestID, locale: locale, maxMilliseconds: maxMilliseconds,
                    endpointMilliseconds: endpointMilliseconds
                )
            case "dictate_cancel":
                guard let requestID = object["request_id"] as? String,
                      self.dictation?.requestID == requestID else { return }
                self.finishDictation(requestID, reason: "cancelled")
            default:
                break
            }
        }
    }

    private func matchConfiguredWakePhrase(_ text: String, segments: [WakePhraseSegment]) -> Int? {
        let recognizedWords = normalized(text).split(separator: " ").map(String.init)
        for (index, phrase) in wakePhrases.enumerated() {
            if phrase == "hey april", matchedWakePhrase(text, segments: segments) == "hey_april" {
                return index
            }
            if phrase == "april wake up", matchedWakePhrase(text, segments: segments) == "april_wake_up" {
                return index
            }
            let words = phrase.split(separator: " ").map(String.init)
            if recognizedWords.count >= words.count,
               (0...(recognizedWords.count - words.count)).contains(where: { offset in
                   Array(recognizedWords[offset..<(offset + words.count)]) == words
               }) {
                // For the two original phrases, preserve the vetted utterance-boundary
                // matcher above; never broaden it into an arbitrary mid-sentence hit.
                if phrase != "hey april" && phrase != "april wake up" { return index }
                if recognizedWords == words { return index }
            }
        }
        return nil
    }

    private func startDictation(
        _ requestID: String, locale: String, maxMilliseconds: Int, endpointMilliseconds: Int
    ) {
        wakePaused = true
        if dictation != nil {
            emit("DICTATION_ERROR|\(requestID)|interrupted")
            return
        }
        guard supportedWakeLocales.contains(locale),
              (2_000...30_000).contains(maxMilliseconds),
              (300...5_000).contains(endpointMilliseconds) else {
            emit("DICTATION_ERROR|\(requestID)|on_device_unavailable")
            return
        }
        guard let selected = SFSpeechRecognizer(locale: Locale(identifier: locale)),
              selected.supportsOnDeviceRecognition, selected.isAvailable else {
            emit("DICTATION_ERROR|\(requestID)|on_device_unavailable")
            return
        }
        guard SFSpeechRecognizer.authorizationStatus() == .authorized,
              AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else {
            emit("DICTATION_ERROR|\(requestID)|permission_denied")
            return
        }
        endCurrentTask()
        guard engine?.isRunning == true else {
            emit("DICTATION_ERROR|\(requestID)|audio_engine_failed")
            return
        }
        let next = SFSpeechAudioBufferRecognitionRequest()
        next.requiresOnDeviceRecognition = true   // NEVER use Apple cloud recognition.
        next.shouldReportPartialResults = true
        next.taskHint = .dictation
        next.contextualStrings = wakePhrases + ["APRIL"]
        generation += 1
        let current = generation
        dictation = DictationSession(
            requestID: requestID, generation: current,
            maxMilliseconds: maxMilliseconds, endpointSilenceMilliseconds: endpointMilliseconds,
            partial: "", lastPartialAt: 0
        )
        dictationRecognizer = selected
        request = next
        tapLock.lock()
        tapRequest = next
        tapGeneration = current
        tapFedRequest = false
        tapLock.unlock()
        task = selected.recognitionTask(with: next) { [weak self] result, error in
            guard let self else { return }
            self.queue.async {
                self.handleDictationCallback(
                    requestID: requestID, generation: current, result: result, error: error
                )
            }
        }
        emit("DICTATION_STATE|listening")
        queue.asyncAfter(deadline: .now() + .milliseconds(maxMilliseconds)) { [weak self] in
            guard let self, let session = self.dictation,
                  session.requestID == requestID, session.generation == current,
                  self.generation == current else { return }
            if session.partial.isEmpty {
                self.finishDictation(requestID, reason: "no_speech")
            } else {
                self.finishDictation(requestID, text: session.partial)
            }
        }
    }

    private func handleDictationCallback(
        requestID: String, generation current: Int,
        result: SFSpeechRecognitionResult?, error: Error?
    ) {
        guard var session = dictation, session.requestID == requestID,
              session.generation == current, generation == current else { return }
        if let result {
            let words = result.bestTranscription.formattedString
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !words.isEmpty {
                session.partial = String(words.prefix(2000))
                session.lastPartialAt = uptime()
                dictation = session
                let duration = session.endpointSilenceMilliseconds
                queue.asyncAfter(deadline: .now() + .milliseconds(duration)) { [weak self] in
                    guard let self, let latest = self.dictation,
                          latest.requestID == requestID, latest.generation == current,
                          self.generation == current, !latest.partial.isEmpty,
                          uptime() - latest.lastPartialAt >= Double(duration) / 1000 else { return }
                    self.finishDictation(latest.requestID, text: latest.partial)
                }
            }
            if result.isFinal {
                if session.partial.isEmpty {
                    finishDictation(session.requestID, reason: "no_speech")
                } else {
                    finishDictation(session.requestID, text: session.partial)
                }
                return
            }
        }
        if let error {
            let category = recognitionErrorCategory(error)
            let reason: String
            switch category {
            case "speech_not_authorized": reason = "permission_denied"
            case "assets_missing", "dictation_disabled": reason = "on_device_unavailable"
            case "speech_service_interrupted", "request_cancelled": reason = "interrupted"
            case "no_speech": reason = "no_speech"
            default: reason = "audio_engine_failed"
            }
            finishDictation(session.requestID, reason: reason)
        }
    }

    private func finishDictation(_ requestID: String, text: String? = nil, reason: String? = nil) {
        guard let session = dictation, session.requestID == requestID else { return }
        dictation = nil
        dictationRecognizer = nil
        endCurrentTask()
        emit("DICTATION_STATE|finished")
        // No text reaches diagnostics, stderr, files or an unrelated parent.
        if let text, !text.isEmpty {
            let bounded = String(text.prefix(2000))
                .replacingOccurrences(of: "|", with: " ")
                .replacingOccurrences(of: "\n", with: " ")
                .replacingOccurrences(of: "\r", with: " ")
            emit("DICTATION_RESULT|\(requestID)|\(bounded)")
        } else {
            let allowed: Set<String> = [
                "no_speech", "on_device_unavailable", "permission_denied",
                "audio_engine_failed", "cancelled", "timeout", "interrupted",
            ]
            emit("DICTATION_ERROR|\(requestID)|\(allowed.contains(reason ?? "") ? reason! : "no_speech")")
        }
        // IMPORTANT: do not call scheduleTaskStart() here. Only wake_resume may
        // unpause wake recognition after the parent ends Conversation Mode.
    }


    init(diagnosticMode: Bool = false) {
        self.diagnosticMode = diagnosticMode
        self.diagnosticDeadline = Date().addingTimeInterval(300)
    }

    private func emitDiagnostic(
        _ kind: String, _ category: String, generation: Int,
        callback: Int, ageMilliseconds: Int, wordCount: Int = 0,
        alternativeCount: Int = 0, alternativeWakeToken: Bool = false,
        wakeCandidate: Bool = false, wakeEmitted: Bool = false,
        wakePhrase: String = "none", errorCategory: String = "none",
        errorCode: Int = 0, wakeDistance: Int = 20
    ) {
        guard diagnosticMode, Date() <= diagnosticDeadline else { return }
        let boundedGeneration = min(100_000, max(1, generation))
        let boundedCallback = min(100_000, callback)
        let boundedCode = min(100_000, max(-100_000, errorCode))
        emit("DIAG|\(kind)|\(category)|\(boundedGeneration)|\(boundedCallback)|\(ageMilliseconds)|\(wordCount)|\(alternativeCount)|\(alternativeWakeToken ? 1 : 0)|\(wakeCandidate ? 1 : 0)|\(wakeEmitted ? 1 : 0)|\(wakePhrase)|\(errorCategory)|\(boundedCode)|\(min(20, max(0, wakeDistance)))")
    }

    /// LISTENING is reported only when microphone buffers are flowing into an
    /// active recognition task, never merely because the engine started.
    private func transition(_ next: ListenerState) {
        guard state != next else { return }
        state = next
        if next == .listening {
            emit("LISTENING")
        } else {
            emit("STATE|\(next.rawValue)")
        }
    }

    // MARK: Startup

    func begin() {
        emit("STATE|starting")
        requestPermissions { [weak self] in
            guard let self else { return }
            self.queue.async { self.startListening() }
        }
    }

    private func requestPermissions(completion: @escaping () -> Void) {
        let speechStatus = SFSpeechRecognizer.authorizationStatus()
        if speechStatus == .notDetermined {
            queue.async { self.transition(.waitingPermission) }
            SFSpeechRecognizer.requestAuthorization { [weak self] status in
                guard let self else { return }
                guard status == .authorized else { fatal("speech_permission_denied") }
                self.requestMicrophone(completion: completion)
            }
        } else if speechStatus == .authorized {
            requestMicrophone(completion: completion)
        } else {
            fatal("speech_permission_denied")
        }
    }

    private func requestMicrophone(completion: @escaping () -> Void) {
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        if status == .notDetermined {
            queue.async { self.transition(.waitingPermission) }
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                guard granted else { fatal("microphone_permission_denied") }
                completion()
            }
        } else if status == .authorized {
            completion()
        } else {
            fatal("microphone_permission_denied")
        }
    }

    /// Prefer a currently available on-device recognizer. A recognizer that
    /// supports on-device recognition but is briefly unavailable (common
    /// right after login) is still returned; the task loop recovers it.
    /// Server recognition is never selected.
    private func makeRecognizer() -> SFSpeechRecognizer? {
        preferredWakeRecognizer()
    }

    private func startListening() {
        guard !running else { return }
        // Launched by an APRIL that already exited: never open the mic.
        guard parentProcess != 1 else { exit(EXIT_SUCCESS) }
        guard let selected = makeRecognizer() else { fatal("on_device_speech_unavailable") }

        // AVAudioEngine can initialize an input node even when CoreAudio has
        // no capture devices. Do not report a listening state unless macOS
        // exposes at least one real audio input to this process.
        let audioInputs = AVCaptureDevice.DiscoverySession(
            deviceTypes: [.builtInMicrophone, .externalUnknown],
            mediaType: .audio,
            position: .unspecified
        ).devices
        guard !audioInputs.isEmpty else { fatal("microphone_unavailable") }

        recognizer = selected
        running = true
        emit("PROFILE|\(requestProfile.name)")
        emit("LOCALE|\(selected.locale.identifier)")
        prepareConfiguredLanguageModel()
        guard startEngine() else {
            running = false
            fatal("microphone_unavailable")
        }
        firstEngineStartUptime = engineStartedUptime
        startRecognitionTask()
        startWatchdog()
    }

    // MARK: Audio engine

    /// Serialize Apple custom-LM compilation; a config change becomes the
    /// next build after the active one finishes, never a second compile.
    private func prepareConfiguredLanguageModel() {
        guard let recognizer else { return }
        guard #available(macOS 14.0, *) else {
            emit("LANGMODEL|failed|0|unsupported_os")
            return
        }
        guard !languageModelPreparing else {
            languageModelNeedsRefresh = true
            return
        }
        languageModelPreparing = true
        emit("LANGMODEL|preparing|0")
        prepareWakeLanguageModel(locale: recognizer.locale, phrases: wakePhrases) {
            [weak self] configuration, pronunciations, state, reason in
            guard let self else { return }
            self.queue.async {
                self.languageModelPrepared(
                    configuration, pronunciations: pronunciations,
                    state: state, failureReason: reason
                )
            }
        }
    }


    private func startEngine() -> Bool {
        tearDownEngine()
        let audio = AVAudioEngine()
        let input = audio.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate > 0 else { return false }
        engine = audio
        tapLock.lock()
        captureEverConfirmed = false
        tapLock.unlock()
        installTap(on: input, format: format)
        engineObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: audio, queue: nil
        ) { [weak self] _ in
            guard let self else { return }
            self.queue.async { self.audioConfigurationChanged() }
        }
        audio.prepare()
        do {
            try audio.start()
        } catch {
            tearDownEngine()
            return false
        }
        engineStartedUptime = uptime()
        return true
    }

    private func installTap(on input: AVAudioInputNode, format: AVAudioFormat) {
        guard !tapInstalled else { return }
        tapInstalled = true
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self else { return }
            let now = uptime()
            self.tapLock.lock()
            self.lastBufferUptime = now
            self.captureEverConfirmed = true
            let activeRequest = self.tapRequest
            let activeGeneration = self.tapGeneration
            let firstBufferForTask = activeRequest != nil && !self.tapFedRequest
            if firstBufferForTask { self.tapFedRequest = true }
            self.tapLock.unlock()
            activeRequest?.append(buffer)
            if firstBufferForTask {
                self.queue.async { self.taskReceivedAudio(generation: activeGeneration) }
            }
        }
    }

    private func tearDownEngine() {
        if let observer = engineObserver {
            NotificationCenter.default.removeObserver(observer)
            engineObserver = nil
        }
        guard let audio = engine else { return }
        if tapInstalled {
            audio.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
        audio.stop()
        engine = nil
    }

    /// Route change, AirPods connection, sleep/wake or another app changing
    /// the input format. Only here (and on a capture stall) is the engine
    /// rebuilt; recognition errors never touch it.
    private func audioConfigurationChanged() {
        guard running, !engineRecoveryPending else { return }
        let now = uptime()
        recentConfigurationChanges = recentConfigurationChanges.filter { now - $0 < 30 } + [now]
        transition(.interrupted)
        if let session = dictation {
            finishDictation(session.requestID, reason: "interrupted")
        }
        endCurrentTask()
        tearDownEngine()
        engineRecoveryPending = true
        // 1.5 s route-settle debounce; repeated interruptions back off 2,4,8...30s.
        let attempt = max(0, recentConfigurationChanges.count - 1)
        let delay: TimeInterval = attempt == 0 ? 1.5 : min(30.0, pow(2.0, Double(min(5, attempt))))
        if attempt > 0 { emit("BACKOFF|\(min(attempt, 1000))") }
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in self?.recoverEngine() }
    }

    private func recoverEngine() {
        engineRecoveryPending = false
        guard running else { return }
        if startEngine() {
            // engineFailures resets only once audio reaches a task: an engine
            // that starts but never delivers buffers must still hit the limit.
            transition(.recovering)
            if !wakePaused { scheduleTaskStart(after: 0.1) }
            return
        }
        engineFailures += 1
        if engineFailures >= engineRecoveryLimit { fail("microphone_unavailable") }
        engineRecoveryPending = true
        let delay = min(30.0, pow(2.0, Double(engineFailures)))
        emit("BACKOFF|\(min(engineFailures, 1000))")
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in self?.recoverEngine() }
    }

    // MARK: Recognition task

    private func scheduleTaskStart(after delay: TimeInterval, rebuildRecognizer: Bool = false) {
        guard running, !taskStartPending else { return }
        taskStartPending = true
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self else { return }
            self.taskStartPending = false
            guard self.running else { return }
            if rebuildRecognizer, let fresh = self.makeRecognizer() {
                self.recognizer = fresh
            }
            self.startRecognitionTask()
        }
    }

    private func startRecognitionTask() {
        guard running, task == nil, !taskStartPending, !engineRecoveryPending else { return }
        guard !wakePaused, engine?.isRunning == true, let recognizer else { return }
        guard recognizer.isAvailable else {
            recoverRecognition()
            return
        }
        let next = SFSpeechAudioBufferRecognitionRequest()
        next.requiresOnDeviceRecognition = true
        next.shouldReportPartialResults = true
        switch requestProfile {
        case .contextualSearch:
            next.taskHint = .search
            next.contextualStrings = wakePhrases + ["APRIL"]
        case .contextual:
            next.contextualStrings = wakePhrases + ["APRIL"]
        case .plain:
            break  // exactly the 781dc8d request
        }
        taskUsesLanguageModel = false
        if #available(macOS 14.0, *), languageModelEnabled,
           let configuration = languageModelConfiguration as? SFSpeechLanguageModel.Configuration {
            next.customizedLanguageModel = configuration
            taskUsesLanguageModel = true
        }
        generation += 1
        let current = generation
        taskStartedUptime = uptime()
        lastResultUptime = 0
        callbackCount = 0
        recognitionResultReported = false
        nonExactReported = false
        wakePhraseLatched = false
        request = next
        tapLock.lock()
        tapRequest = next
        tapGeneration = current
        tapFedRequest = false
        tapLock.unlock()
        emitDiagnostic("task", "started", generation: current, callback: 0, ageMilliseconds: 0)
        task = recognizer.recognitionTask(with: next) { [weak self] result, error in
            guard let self else { return }
            self.queue.async {
                self.handleCallback(generation: current, result: result, error: error)
            }
        }
        scheduleRenewal(generation: current, after: renewalInterval, deferrals: 0)
    }

    /// Ends the active task. Incrementing the generation first makes every
    /// late callback and pending timer for the old task a no-op, so a
    /// cancelled task can never restart, latch or report anything.
    private func endCurrentTask() {
        generation += 1
        let oldTask = task
        let oldRequest = request
        task = nil
        request = nil
        tapLock.lock()
        tapRequest = nil
        tapFedRequest = false
        tapLock.unlock()
        oldRequest?.endAudio()
        oldTask?.cancel()
    }

    private func restartTask(expected: Int, after delay: TimeInterval, rebuildRecognizer: Bool = false) {
        guard running, generation == expected else { return }
        endCurrentTask()
        scheduleTaskStart(after: delay, rebuildRecognizer: rebuildRecognizer)
    }

    private func recoverRecognition() {
        transientFailures = min(transientFailures + 1, 1_000)
        if transientFailures >= transientFailureLimit { fail("speech_service_unavailable") }
        transition(.recovering)
        if task != nil { endCurrentTask() }
        scheduleTaskStart(
            after: transientRetryDelay(failures: transientFailures),
            rebuildRecognizer: transientFailures >= 3
        )
    }

    private func languageModelPrepared(
        _ configuration: NSObject?, pronunciations: Int,
        state: String, failureReason: String?
    ) {
        languageModelPreparing = false
        guard running else { return }
        if languageModelNeedsRefresh {
            languageModelNeedsRefresh = false
            prepareConfiguredLanguageModel()
            return
        }
        let suffix = failureReason.map { "|\($0)" } ?? ""
        emit("LANGMODEL|\(state)|\(min(99, max(0, pronunciations)))\(suffix)")
        guard let configuration, languageModelEnabled else { return }
        languageModelConfiguration = configuration
        // Apply now unless words are arriving; otherwise at the next renewal.
        let speaking = lastResultUptime != 0 && uptime() - lastResultUptime < renewalSpeechGuard
        if task != nil && !speaking {
            restartTask(expected: generation, after: 0.1)
        }
    }

    private func taskReceivedAudio(generation current: Int) {
        guard running, generation == current, task != nil else { return }
        engineFailures = 0
        if !wakePaused { transition(.listening) }
    }

    private func scheduleRenewal(generation expected: Int, after delay: TimeInterval, deferrals: Int) {
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, self.running, self.generation == expected else { return }
            let sinceResult = self.lastResultUptime == 0
                ? TimeInterval.infinity : uptime() - self.lastResultUptime
            if shouldDeferRenewal(sinceLastResult: sinceResult, deferrals: deferrals) {
                self.scheduleRenewal(generation: expected, after: 1.0, deferrals: deferrals + 1)
                return
            }
            self.restartTask(expected: expected, after: 0.1)
        }
    }

    private func handleCallback(
        generation current: Int, result: SFSpeechRecognitionResult?, error: Error?
    ) {
        // Stale callback from a task we already ended.
        guard running, generation == current else { return }
        guard !wakePaused else { return }
        callbackCount += 1
        let callback = callbackCount
        let now = uptime()
        let taskAge = now - taskStartedUptime
        let age = min(300_000, max(0, Int(taskAge * 1000)))
        if let result {
            // Never emit transcription text: only fixed codes indicating
            // whether Apple's recognizer returned a result and whether the
            // exact, owner-configured wake phrase was matched.
            let text = result.bestTranscription.formattedString
            let spoken = normalized(text)
            let segmentData = result.bestTranscription.segments.map {
                WakePhraseSegment(
                    text: $0.substring,
                    alternatives: Array($0.alternativeSubstrings.prefix(8)),
                    timestamp: $0.timestamp,
                    duration: $0.duration,
                    confidence: $0.confidence
                )
            }
            let phraseIndex = matchConfiguredWakePhrase(text, segments: segmentData)
            let wakePhrase = phraseIndex.map(String.init)
            let wakeDistance = diagnosticMode ? nearestWakeWindow(segmentData).distance : 20
            let isWake = phraseIndex != nil
            let category = recognitionCategory(text)
            let alternatives = result.bestTranscription.segments.flatMap(\.alternativeSubstrings)
            let alternativeWakeToken = alternatives.contains {
                let candidate = normalized($0).split(separator: " ")
                return candidate.contains("hey")
                    || candidate.contains("april")
                    || candidate.contains("wake")
            }
            let hasWakeWords = wakePhrases.contains { phrase in
                (" " + spoken + " ").contains(" " + phrase + " ")
            }
            if !spoken.isEmpty {
                lastResultUptime = now
                transientFailures = 0
                serviceMissingFailures = 0
                shortRoutineEndings = 0
                if state == .listening || state == .recovering { transition(.recognizing) }
            }
            let reportResult = !recognitionResultReported
            recognitionResultReported = true
            let reportNonExact = hasWakeWords && !isWake && !nonExactReported
            if reportNonExact { nonExactReported = true }
            let shouldEmit = isWake && !wakePhraseLatched
                && now - lastDetectionUptime >= detectionCooldown
            wakePhraseLatched = isWake
            if shouldEmit { lastDetectionUptime = now }
            if reportResult { emit("RECOGNITION_RESULT") }
            if reportNonExact { emit("RECOGNITION_NONEXACT") }
            emitDiagnostic(
                result.isFinal ? "final" : "partial", category,
                generation: current,
                callback: callback, ageMilliseconds: age,
                wordCount: min(100, spoken.split(separator: " ").count),
                alternativeCount: min(100, alternatives.count),
                alternativeWakeToken: alternativeWakeToken,
                wakeCandidate: isWake, wakeEmitted: shouldEmit,
                wakePhrase: wakePhrase ?? "none",
                wakeDistance: wakeDistance
            )
            if shouldEmit, let wakePhrase {
                emit("DETECTED|\(wakePhrase)")
                // Start a fresh task: the cumulative transcript of this one
                // still contains the phrase and would latch out a repeat.
                restartTask(expected: current, after: 0.2)
                return
            }
        }
        if let error {
            handleTaskError(error, generation: current, taskAge: taskAge, callback: callback, age: age)
            return
        }
        if result == nil {
            emitDiagnostic(
                "no_result", "empty", generation: current,
                callback: callback, ageMilliseconds: age
            )
        }
        if result?.isFinal == true {
            restartTask(expected: current, after: routineRestartDelay(taskAge: taskAge))
        }
    }

    private func handleTaskError(
        _ error: Error, generation current: Int, taskAge: TimeInterval,
        callback: Int, age: Int
    ) {
        let failure = error as NSError
        let disposition = taskEnd(domain: failure.domain, code: failure.code)
        emitDiagnostic(
            "error", "callback_error", generation: current,
            callback: callback, ageMilliseconds: age,
            errorCategory: recognitionErrorCategory(error),
            errorCode: failure.code
        )
        if taskAge >= healthyTaskAge {
            transientFailures = 0
            shortRoutineEndings = 0
        }
        // A custom vocabulary the recognizer refuses is dropped for the rest
        // of this helper's life; listening continues exactly as before.
        if disposition == .transient, taskAge < instantRejectionAge,
           lastResultUptime == 0, taskUsesLanguageModel {
            languageModelEnabled = false
            emit("LANGMODEL|rejected|0")
            restartTask(expected: current, after: 0.3)
            return
        }
        // The recognizer rejected the request itself (no audio or result
        // reached it): step down to simpler settings instead of backing off.
        if disposition == .transient, taskAge < instantRejectionAge,
           lastResultUptime == 0, let simpler = requestProfile.simpler {
            requestProfile = simpler
            emit("PROFILE|\(simpler.name)")
            restartTask(expected: current, after: 0.3)
            return
        }
        switch disposition {
        case .routine:
            // A quiet room ends on-device tasks with "no speech" all the time.
            // 9c61ce2 counted these as failures and backed off for up to 30 s
            // with no task running: that was the wake regression.
            serviceMissingFailures = 0
            if taskAge < 1.0 && lastResultUptime == 0 {
                shortRoutineEndings += 1
            } else {
                shortRoutineEndings = 0
            }
            if shortRoutineEndings < shortRoutineEndingLimit {
                restartTask(expected: current, after: routineRestartDelay(taskAge: taskAge))
                return
            }
            // Tasks dying instantly are not silence; back off like a fault.
            emit("RECOGNITION_ERROR")
            recoverRecognition()
        case .serviceMissing:
            emit("RECOGNITION_ERROR")
            serviceMissingFailures += 1
            if serviceMissingFailures >= serviceMissingLimit { fail("on_device_speech_unavailable") }
            recoverRecognition()
        case .transient:
            emit("RECOGNITION_ERROR")
            recoverRecognition()
        }
    }

    // MARK: Health, shutdown

    private func startWatchdog() {
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + 2, repeating: 2)
        timer.setEventHandler { [weak self] in self?.checkHealth() }
        watchdog = timer
        timer.resume()
    }

    private func checkHealth() {
        guard running else { return }
        // APRIL died without closing us: release the microphone.
        if getppid() != parentProcess {
            shutdown()
            exit(EXIT_SUCCESS)
        }
        guard engine != nil, !engineRecoveryPending else { return }
        if wakePaused && dictation == nil { return }
        let now = uptime()
        tapLock.lock()
        let lastBuffer = lastBufferUptime
        let confirmed = captureEverConfirmed
        tapLock.unlock()
        if !confirmed {
            guard now - engineStartedUptime >= initialCaptureTimeout else { return }
            // A rebuilt engine that never delivers audio counts as a failed
            // recovery; the initial engine failing closed is unchanged.
            if engineStartedUptime == firstEngineStartUptime { fail("microphone_unavailable") }
            engineFailures += 1
            if engineFailures >= engineRecoveryLimit { fail("microphone_unavailable") }
            audioConfigurationChanged()
            return
        }
        if now - max(lastBuffer, engineStartedUptime) >= captureStallTimeout {
            // Capture stopped without a configuration notification.
            audioConfigurationChanged()
        }
    }

    private func shutdown() {
        running = false
        watchdog?.cancel()
        watchdog = nil
        endCurrentTask()
        tearDownEngine()
    }

    private func fail(_ code: String) -> Never {
        shutdown()
        fatal(code)
    }

    /// Called from the main-thread signal handler before exit.
    func stopForExit() {
        queue.sync { self.shutdown() }
    }
}

private let supportedWakeLocales = ["en_GB", "en_US", "en_IE", "en_IN", "en_AU"]
private let defaultWakePhrases = ["hey april"]
private let wakeLanguageModelFailureReasons: Set<String> = [
    "assets_unavailable", "prepare_failed", "compile_failed",
]

/// Word hints for Apple's on-device recognizer. Live log 13:13: said with a
/// small pause, "Hey ... April" was recognized; said quickly, "April" came
/// out as a different word after "Hey". The standalone and comma forms bias
/// the recognizer toward "April" in both deliveries.
private let wakeContextualStrings = ["Hey April", "April wake up", "April", "Hey, April"]

/// The Mac's own English locale first (it matches the owner's Dictation
/// setup and accent), then the previously used defaults. Server recognition
/// is never selected.
private func preferredWakeRecognizer(first override: String? = nil) -> SFSpeechRecognizer? {
    let current = String(Locale.current.identifier.prefix(5))
    let preferred = ([override ?? current, current] + supportedWakeLocales)
        .filter { supportedWakeLocales.contains($0) }
    var seen = Set<String>()
    let ordered = preferred.filter { seen.insert($0).inserted }
    let candidates = ordered.compactMap {
        SFSpeechRecognizer(locale: Locale(identifier: $0))
    }.filter { $0.supportsOnDeviceRecognition }
    return candidates.first(where: { $0.isAvailable }) ?? candidates.first
}

/// Owner-run tuning probe: `APRILWakeHelper --probe-transcripts`.
///
/// Prints what Apple's on-device recognizer hears, for 20 seconds, to the
/// terminal that started it and nowhere else. APRIL never launches this
/// mode, nothing is written to live.log or any file, and the process exits
/// when the time is up. It exists so the owner can see how a fast
/// "Hey April" is being transcribed without adding transcripts to logs.
private final class TranscriptProbe {
    private let engine = AVAudioEngine()
    private let locale: String?
    private var task: SFSpeechRecognitionTask?
    private var lastLine = ""

    init(locale: String?) {
        self.locale = locale
    }

    func start() {
        SFSpeechRecognizer.requestAuthorization { status in
            guard status == .authorized else { fatal("speech_permission_denied") }
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                guard granted else { fatal("microphone_permission_denied") }
                DispatchQueue.main.async { self.listen() }
            }
        }
    }

    private func listen() {
        guard let recognizer = preferredWakeRecognizer(first: locale) else {
            fatal("on_device_speech_unavailable")
        }
        guard #available(macOS 14.0, *) else {
            capture(with: recognizer, configuration: nil)
            return
        }
        print("PROBE preparing custom vocabulary for \(recognizer.locale.identifier)...")
        prepareWakeLanguageModel(
            locale: recognizer.locale, phrases: defaultWakePhrases
        ) { configuration, pronunciations, state, reason in
            DispatchQueue.main.async {
                let reasonCode = reason.flatMap { reason in
                    wakeLanguageModelFailureReasons.contains(reason) ? reason : nil
                } ?? "none"
                print(
                    "PROBE custom vocabulary: \(state), \(pronunciations) pronunciations usable, "
                        + "reason=\(reasonCode)"
                )
                if pronunciations == 0 {
                    let symbols = SFCustomLanguageModelData.supportedPhonemes(locale: recognizer.locale)
                    print("PROBE supported X-SAMPA symbols: \(symbols.joined(separator: " "))")
                }
                self.capture(with: recognizer, configuration: configuration)
            }
        }
    }

    private func capture(with recognizer: SFSpeechRecognizer, configuration: NSObject?) {
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.contextualStrings = wakeContextualStrings
        if #available(macOS 14.0, *), let model = configuration as? SFSpeechLanguageModel.Configuration {
            request.customizedLanguageModel = model
        }
        let input = engine.inputNode
        input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0)) { buffer, _ in
            request.append(buffer)
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            fatal("microphone_unavailable")
        }
        print("PROBE \(recognizer.locale.identifier): speak now; stops in 20 s. Words shown here only.")
        task = recognizer.recognitionTask(with: request) { result, error in
            if let result {
                let segments = result.bestTranscription.segments
                let shown = segments.map { segment -> String in
                    let alternatives = segment.alternativeSubstrings.prefix(8).joined(separator: "/")
                    let start = String(format: "%.2f", segment.timestamp)
                    return alternatives.isEmpty
                        ? "\(segment.substring)@\(start)"
                        : "\(segment.substring)@\(start){\(alternatives)}"
                }.joined(separator: " ")
                let data = segments.map {
                    WakePhraseSegment(
                        text: $0.substring, alternatives: Array($0.alternativeSubstrings.prefix(8)),
                        timestamp: $0.timestamp, duration: $0.duration, confidence: $0.confidence
                    )
                }
                let text = result.bestTranscription.formattedString
                let match = matchedWakePhrase(text, segments: data) ?? "none"
                let line = "\(result.isFinal ? "FINAL" : "heard") \(shown)  -> match=\(match) distance=\(nearestWakeWindow(data).distance)"
                if line != self.lastLine {
                    self.lastLine = line
                    print(line)
                }
            }
            if let error {
                let failure = error as NSError
                print("PROBE error \(failure.domain) \(failure.code)")
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) {
            request.endAudio()
            self.task?.cancel()
            input.removeTap(onBus: 0)
            self.engine.stop()
            print("PROBE finished")
            exit(EXIT_SUCCESS)
        }
    }
}

private func printStatus() {
    let speech = SFSpeechRecognizer.authorizationStatus().rawValue
    let microphone = AVCaptureDevice.authorizationStatus(for: .audio).rawValue
    let recognizers = ["en_GB", "en_US", "en_IE"].compactMap { language in
        SFSpeechRecognizer(locale: Locale(identifier: language))
    }
    let onDeviceSupported = recognizers.contains { $0.supportsOnDeviceRecognition }
    let onDevice = recognizers.contains { recognizer in
        let language = recognizer.locale.identifier
        guard ["en_GB", "en_US", "en_IE"].contains(language) else { return false }
        return recognizer.isAvailable && recognizer.supportsOnDeviceRecognition
    }
    let bundleID = Bundle.main.bundleIdentifier ?? "unidentified"
    emit("STATUS bundle=\(bundleID) speech=\(speech) microphone=\(microphone) on_device_supported=\(onDeviceSupported) on_device=\(onDevice)")
}

// A closed pipe must surface as a write error (handled in emit), not kill us
// mid-shutdown with the microphone still open.
signal(SIGPIPE, SIG_IGN)

let arguments = Array(CommandLine.arguments.dropFirst())
if arguments == ["--status"] {
    printStatus()
} else if arguments == ["--self-test-matcher"] {
    guard matcherSelfTest() else {
        emit("MATCHER_TESTS_FAILED")
        exit(EXIT_FAILURE)
    }
    emit("MATCHER_TESTS_OK")
} else if arguments.first == "--probe-transcripts"
    && (arguments.count == 1
        || (arguments.count == 2 && supportedWakeLocales.contains(arguments[1]))) {
    // Optional second argument: one of supportedWakeLocales, e.g. en_IN.
    setvbuf(stdout, nil, _IOLBF, 0)
    let probe = TranscriptProbe(locale: arguments.count == 2 ? arguments[1] : nil)
    probe.start()
    withExtendedLifetime(probe) { RunLoop.main.run() }
} else if arguments == ["--probe-language-model"] {
    setvbuf(stdout, nil, _IOLBF, 0)
    if #available(macOS 14.0, *) {
        runLanguageModelProbe()
        RunLoop.main.run()
    } else {
        print("LMPROBE unavailable: needs macOS 14")
    }
} else if arguments == ["--self-test-policy"] {
    guard policySelfTest() else {
        emit("POLICY_TESTS_FAILED")
        exit(EXIT_FAILURE)
    }
    emit("POLICY_TESTS_OK")
} else if arguments == ["--listen"] || arguments == ["--listen", "--diagnostics"] {
    let listener = WakeListener(diagnosticMode: arguments.contains("--diagnostics"))
    // APRIL stops the helper with SIGTERM. Tear the tap, engine and task down
    // deterministically so no stale microphone capture survives a restart.
    var signalSources: [DispatchSourceSignal] = []
    for value in [SIGTERM, SIGINT, SIGHUP] {
        signal(value, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: value, queue: .main)
        source.setEventHandler {
            listener.stopForExit()
            exit(EXIT_SUCCESS)
        }
        source.resume()
        signalSources.append(source)
    }
    listener.begin()
    // Same framing and pipe; JSON commands arrive on stdin while the main
    // run loop handles AVAudioEngine notifications and Apple Speech callbacks.
    DispatchQueue.global(qos: .userInitiated).async {
        while let line = readLine() {
            listener.acceptCommand(line)
        }
        listener.stopForExit()
        exit(EXIT_SUCCESS)
    }
    // All AVAudioEngine/recognizer callbacks capture the listener weakly.
    // Explicitly retain it throughout the run loop: ARC may otherwise
    // release an object after its final direct method call.
    withExtendedLifetime(listener) {
        withExtendedLifetime(signalSources) {
            RunLoop.main.run()
        }
    }
} else {
    emit("ERROR invalid_option")
    exit(EXIT_FAILURE)
}
