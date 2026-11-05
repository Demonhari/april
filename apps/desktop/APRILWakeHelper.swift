import AVFoundation
import Foundation
import Speech

private func emit(_ value: String) {
    let data = Data((value + "\n").utf8)
    FileHandle.standardOutput.write(data)
}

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
    let startGrace: TimeInterval = 1.25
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
                hasBoundary = startTime <= startGrace
            } else {
                let previousEnd = segments[start - 1].timestamp + segments[start - 1].duration
                hasBoundary = startTime - previousEnd >= requiredPause
            }
            guard hasBoundary else { continue }

            func matches(_ segmentIndex: Int, _ phraseIndex: Int, _ phraseEnd: TimeInterval) -> Bool {
                guard segmentIndex < segments.count,
                      segments[segmentIndex].confidence >= minimumConfidence else { return false }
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
}

private final class WakeListener {
    private let queue = DispatchQueue(label: "local.april.wake.listener")
    private let stateLock = NSLock()
    private var engine: AVAudioEngine?
    private var recognizer: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var running = false
    private var tapInstalled = false
    private var lastDetection = Date.distantPast
    private var taskGeneration = 0
    private var wakePhraseLatched = false
    private var captureConfirmed = false
    private var recognitionResultReported = false
    private var nonExactReported = false
    private let diagnosticMode: Bool
    private let diagnosticDeadline: Date
    private var taskStarted = Date()
    private var callbackCount = 0
    private var consecutiveTaskFailures = 0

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
        errorCode: Int = 0
    ) {
        guard diagnosticMode, Date() <= diagnosticDeadline else { return }
        emit("DIAG|\(kind)|\(category)|\(generation)|\(callback)|\(ageMilliseconds)|\(wordCount)|\(alternativeCount)|\(alternativeWakeToken ? 1 : 0)|\(wakeCandidate ? 1 : 0)|\(wakeEmitted ? 1 : 0)|\(wakePhrase)|\(errorCategory)|\(errorCode)")
    }

    func begin() {
        requestPermissions { [weak self] in
            guard let self else { return }
            self.queue.async { self.startEngine() }
        }
    }

    private func requestPermissions(completion: @escaping () -> Void) {
        let speechStatus = SFSpeechRecognizer.authorizationStatus()
        if speechStatus == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { [weak self] status in
                guard let self else { return }
                guard status == .authorized else {
                    emit("ERROR speech_permission_denied")
                    exit(EXIT_FAILURE)
                }
                self.requestMicrophone(completion: completion)
            }
        } else if speechStatus == .authorized {
            requestMicrophone(completion: completion)
        } else {
            emit("ERROR speech_permission_denied")
            exit(EXIT_FAILURE)
        }
    }

    private func requestMicrophone(completion: @escaping () -> Void) {
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        if status == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                if granted {
                    completion()
                } else {
                    emit("ERROR microphone_permission_denied")
                    exit(EXIT_FAILURE)
                }
            }
        } else if status == .authorized {
            completion()
        } else {
            emit("ERROR microphone_permission_denied")
            exit(EXIT_FAILURE)
        }
    }

    private func startEngine() {
        let supportedLocales = ["en_GB", "en_US", "en_IE"]
        guard let selected = supportedLocales.lazy.compactMap({
            SFSpeechRecognizer(locale: Locale(identifier: $0))
        }).first(where: { $0.isAvailable && $0.supportsOnDeviceRecognition }) else {
            emit("ERROR on_device_speech_unavailable")
            exit(EXIT_FAILURE)
        }

        // AVAudioEngine can initialize an input node even when CoreAudio has
        // no capture devices. Do not report a listening state unless macOS
        // exposes at least one real audio input to this process.
        let audioInputs = AVCaptureDevice.DiscoverySession(
            deviceTypes: [.builtInMicrophone, .externalUnknown],
            mediaType: .audio,
            position: .unspecified
        ).devices
        guard !audioInputs.isEmpty else {
            emit("ERROR microphone_unavailable")
            exit(EXIT_FAILURE)
        }

        let audio = AVAudioEngine()
        let input = audio.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0 else {
            emit("ERROR microphone_unavailable")
            exit(EXIT_FAILURE)
        }
        recognizer = selected
        engine = audio
        running = true
        captureConfirmed = false
        installTap(on: input, format: format)
        audio.prepare()
        do {
            try audio.start()
            startRecognitionTask()
            queue.asyncAfter(deadline: .now() + 7) { [weak self] in
                guard let self, self.running else { return }
                self.stateLock.lock()
                let receivedAudio = self.captureConfirmed
                self.stateLock.unlock()
                if !receivedAudio {
                    emit("ERROR microphone_unavailable")
                    exit(EXIT_FAILURE)
                }
            }
        } catch {
            running = false
            removeTap()
            engine = nil
            emit("ERROR microphone_unavailable")
            exit(EXIT_FAILURE)
        }
    }

    private func installTap(on input: AVAudioInputNode, format: AVAudioFormat) {
        guard !tapInstalled else { return }
        tapInstalled = true
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self else { return }
            self.stateLock.lock()
            let activeRequest = self.request
            let firstBuffer = !self.captureConfirmed
            if firstBuffer { self.captureConfirmed = true }
            self.stateLock.unlock()
            activeRequest?.append(buffer)
            if firstBuffer {
                self.queue.async { emit("LISTENING") }
            }
        }
    }

    private func startRecognitionTask() {
        guard running, let recognizer else { return }
        let next = SFSpeechAudioBufferRecognitionRequest()
        next.requiresOnDeviceRecognition = true
        next.shouldReportPartialResults = true
        next.taskHint = .search
        next.contextualStrings = ["Hey April", "April wake up"]
        stateLock.lock()
        taskGeneration += 1
        let generation = taskGeneration
        taskStarted = Date()
        callbackCount = 0
        recognitionResultReported = false
        nonExactReported = false
        wakePhraseLatched = false
        request = next
        stateLock.unlock()
        emitDiagnostic("task", "started", generation: generation, callback: 0, ageMilliseconds: 0)
        task = recognizer.recognitionTask(with: next) { [weak self] result, error in
            guard let self else { return }
            self.stateLock.lock()
            guard self.running && self.taskGeneration == generation else {
                self.stateLock.unlock()
                return
            }
            self.callbackCount += 1
            let callback = self.callbackCount
            let startedAt = self.taskStarted
            self.stateLock.unlock()
            let age = min(300_000, max(0, Int(Date().timeIntervalSince(startedAt) * 1000)))
            if let result {
                // Never emit transcription text: only fixed codes indicating
                // whether Apple's recognizer returned a result and whether the
                // exact, owner-configured wake phrase was matched.
                let spoken = normalized(result.bestTranscription.formattedString)
                let segmentData = result.bestTranscription.segments.map {
                    WakePhraseSegment(
                        text: $0.substring,
                        alternatives: Array($0.alternativeSubstrings.prefix(8)),
                        timestamp: $0.timestamp,
                        duration: $0.duration,
                        confidence: $0.confidence
                    )
                }
                let wakePhrase = Self.matchedWakePhrase(
                    result.bestTranscription.formattedString, segments: segmentData
                )
                let isWake = wakePhrase != nil
                let category = recognitionCategory(result.bestTranscription.formattedString)
                let alternatives = result.bestTranscription.segments
                    .flatMap(\.alternativeSubstrings)
                let alternativeWakeToken = alternatives.contains {
                    let candidate = normalized($0).split(separator: " ")
                    return candidate.contains("hey")
                        || candidate.contains("april")
                        || candidate.contains("wake")
                }
                let hasWakeWords = (" " + spoken + " ").contains(" hey april ")
                    || (" " + spoken + " ").contains(" april wake up ")
                self.stateLock.lock()
                let now = Date()
                let reportResult = !self.recognitionResultReported
                if reportResult { self.recognitionResultReported = true }
                let reportNonExact = hasWakeWords && !isWake && !self.nonExactReported
                if reportNonExact { self.nonExactReported = true }
                guard self.taskGeneration == generation else {
                    self.stateLock.unlock()
                    return
                }
                let shouldEmit = isWake && !self.wakePhraseLatched
                    && now.timeIntervalSince(self.lastDetection) >= 12
                if isWake { self.wakePhraseLatched = true }
                else { self.wakePhraseLatched = false }
                if shouldEmit { self.lastDetection = now }
                self.stateLock.unlock()
                if reportResult { emit("RECOGNITION_RESULT") }
                if reportNonExact { emit("RECOGNITION_NONEXACT") }
                self.emitDiagnostic(
                    result.isFinal ? "final" : "partial", category,
                    generation: generation,
                    callback: callback, ageMilliseconds: age,
                    wordCount: min(100, spoken.split(separator: " ").count),
                    alternativeCount: min(100, alternatives.count),
                    alternativeWakeToken: alternativeWakeToken,
                    wakeCandidate: isWake, wakeEmitted: shouldEmit,
                    wakePhrase: wakePhrase ?? "none"
                )
                if shouldEmit, let wakePhrase { emit("DETECTED|\(wakePhrase)") }
            }
            if let error {
                emit("RECOGNITION_ERROR")
                self.emitDiagnostic(
                    "error", "callback_error", generation: generation,
                    callback: callback, ageMilliseconds: age,
                    errorCategory: recognitionErrorCategory(error),
                    errorCode: (error as NSError).code
                )
                self.stateLock.lock()
                self.consecutiveTaskFailures = min(10, self.consecutiveTaskFailures + 1)
                let failureCount = self.consecutiveTaskFailures
                self.stateLock.unlock()
                let retryDelay = min(30.0, 0.5 * pow(2.0, Double(failureCount - 1)))
                self.queue.asyncAfter(deadline: .now() + retryDelay) {
                    self.restartRecognitionTask(expectedGeneration: generation)
                }
            } else if result == nil {
                self.emitDiagnostic(
                    "no_result", "empty", generation: generation,
                    callback: callback, ageMilliseconds: age
                )
            }
            if result?.isFinal == true {
                self.queue.asyncAfter(deadline: .now() + 0.5) {
                    self.restartRecognitionTask(expectedGeneration: generation)
                }
            } else if result != nil {
                self.stateLock.lock()
                self.consecutiveTaskFailures = 0
                self.stateLock.unlock()
            }
        }
        queue.asyncAfter(deadline: .now() + 42) { [weak self] in
            self?.restartRecognitionTask(expectedGeneration: generation)
        }
    }

    private func restartRecognitionTask(expectedGeneration: Int) {
        stateLock.lock()
        guard running && taskGeneration == expectedGeneration else {
            stateLock.unlock()
            return
        }
        taskGeneration += 1
        let oldTask = task
        let oldRequest = request
        task = nil
        request = nil
        let failedBeforeRestart = consecutiveTaskFailures > 0
        stateLock.unlock()
        oldRequest?.endAudio()
        oldTask?.cancel()
        // Speech may keep a cancelled task active briefly. Allow its callback
        // queue to drain before creating a new task.
        queue.asyncAfter(deadline: .now() + (failedBeforeRestart ? 0.25 : 0.1)) { [weak self] in
            self?.startRecognitionTask()
        }
    }

    private func removeTap() {
        guard tapInstalled, let engine else { return }
        engine.inputNode.removeTap(onBus: 0)
        tapInstalled = false
    }

    static func matchedWakePhrase(
        _ text: String, segments: [WakePhraseSegment]
    ) -> String? {
        let command = normalized(text)
        if command == "hey april" { return "hey_april" }
        if command == "april wake up" { return "april_wake_up" }
        return utteranceBoundaryWakePhrase(segments)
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

let arguments = Array(CommandLine.arguments.dropFirst())
if arguments == ["--status"] {
    printStatus()
} else if arguments == ["--self-test-matcher"] {
    guard matcherSelfTest() else {
        emit("MATCHER_TESTS_FAILED")
        exit(EXIT_FAILURE)
    }
    emit("MATCHER_TESTS_OK")
} else if arguments == ["--listen"] || arguments == ["--listen", "--diagnostics"] {
    let listener = WakeListener(diagnosticMode: arguments.contains("--diagnostics"))
    listener.begin()
    // All AVAudioEngine/recognizer callbacks capture the listener weakly.
    // Explicitly retain it throughout the run loop: ARC may otherwise
    // release an object after its final direct method call.
    withExtendedLifetime(listener) {
        RunLoop.main.run()
    }
} else {
    emit("ERROR invalid_option")
    exit(EXIT_FAILURE)
}
