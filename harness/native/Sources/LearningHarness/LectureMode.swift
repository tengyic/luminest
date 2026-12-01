import AVFoundation
import SwiftUI

// A 45-minute auto-lecture.
//
// The lesson procedure makes the learner choose the next activity. This surface does the
// opposite: it plays a compiled storyboard — speech, a page turn, one image or video, and a
// fresh whiteboard page — without asking the learner to drive. The server owns the
// storyboard and the board mutations; this file is the theatre.

struct LectureSegment: Identifiable {
    let index: Int
    let title: String
    let narration: String
    let bullets: [String]
    let duration: Int
    let speech: Int
    let pause: Int

    var id: Int { index }

    init(_ json: JSON) {
        index = json["index"].int
        title = json["title"].string
        narration = json["narration"].string
        bullets = json["bullets"].array.map(\.string).filter { !$0.isEmpty }
        duration = max(1, json["duration_seconds"].int)
        speech = max(0, json["speech_seconds"].int)
        pause = max(0, json["pause_seconds"].int)
    }
}

struct LecturePlan {
    let title: String
    let segments: [LectureSegment]
    let source: String
    /// The provider's own reason when the storyboard is a canned fallback.
    let modelReason: String

    init(_ json: JSON) {
        title = json["title"].string
        segments = json["segments"].array.map(LectureSegment.init)
        source = json["source"].string
        modelReason = json["model_reason"].string
    }

    var totalSeconds: Int { segments.reduce(0) { $0 + $1.duration } }
}

@MainActor
final class LectureStore: ObservableObject {
    @Published var plan: LecturePlan?
    @Published var segment: LectureSegment?
    @Published var media: JSON = .null
    /// Clips the server queues for this page, spoken by the same VoiceStudio engine as
    /// the tutor. Empty when the segment carries no speech.
    @Published var speechClips: [String] = []
    @Published var speechState = ""
    /// Why the server could not queue VoiceStudio clips, in words the learner can act on.
    @Published var speechReason = ""
    @Published var index = 0
    @Published var boardID = ""
    @Published var boardVersion = 0
    @Published var error = ""
    @Published var busy = false
    private let api: APIClient

    init(api: APIClient) { self.api = api }

    private func path(_ conceptID: String, _ suffix: String) -> String {
        let encoded = conceptID.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? conceptID
        return "/lecture/\(encoded)\(suffix)"
    }

    func start(conceptID: String) async {
        busy = true; error = ""
        defer { busy = false }
        do {
            let value = try await api.json(path(conceptID, "/start?minutes=45"),
                                           method: "POST", body: [String: Any](),
                                           // Compiling 15 narrated segments calls the model
                                           // and took ~51 s on this machine. `timeout:` only
                                           // bounds the gap between packets; the default
                                           // session's 45 s *resource* cap was what aborted
                                           // it ("请求超时"). longWait uses a session whose
                                           // resource cap is 15 minutes.
                                           timeout: 180, longWait: true)
            plan = LecturePlan(value["lecture"])
            boardID = value["board_id"].string
            boardVersion = value["board_version"].int
            index = 0
            error = ""
        } catch {
            self.error = (error as? AppFailure)?.message ?? error.localizedDescription
        }
    }

    func load(index wanted: Int, conceptID: String) async {
        busy = true
        defer { busy = false }
        do {
            // Query items rather than a baked "?minutes=45": the API client replaces the
            // whole query when one is supplied, so minutes has to travel here too. Voice
            // and tone are resolved on this Mac and ride in on every page, so the lecture
            // keeps the same teacher's voice as the tutor and the read-aloud button.
            var query: [URLQueryItem] = [URLQueryItem(name: "minutes", value: "45")]
            if let store = AppStore.current {
                query.append(URLQueryItem(name: "voice", value: store.effectiveVoice))
                query.append(URLQueryItem(name: "tone", value: store.effectiveTone))
            }
            let value = try await api.json(path(conceptID, "/segment/\(wanted)"),
                                           method: "POST", body: [String: Any](),
                                           query: query, timeout: 120, longWait: true)
            segment = LectureSegment(value["segment"])
            media = value["media"]
            let speech = value["speech"]
            // A clip is a *descriptor* object (url, digest, state), not a bare path.
            // Reading `.string` on each element silently produced an empty queue, so
            // every page fell through to the Mac's voice even when VoiceStudio worked.
            speechClips = speech["clips"].array.compactMap { clip in
                let url = clip["url"].string
                return url.isEmpty ? nil : url
            }
            speechState = speech["state"].string
            speechReason = speech["reason"].string
            boardID = value["board_id"].string.isEmpty ? boardID : value["board_id"].string
            boardVersion = value["board_version"].int
            index = value["index"].int
            error = ""
        } catch {
            self.error = (error as? AppFailure)?.message ?? error.localizedDescription
        }
    }
}

/// The lecture's voice: the same clips the tutor speaks with.
///
/// This used to be the Mac's `AVSpeechSynthesizer`, which meant entering a lecture swapped
/// the teacher's voice mid-session — the tutor in VoiceStudio, the lecture in the system
/// robot. The server now plans each page as an ordered queue of clips through the same
/// engine (``/lecture/{concept}/segment/{n}`` returns ``speech``), and this player fetches
/// and plays them in order.
///
/// Why clips rather than one recording: the engine renders slower than the voice is heard,
/// so a page delivered as one file is silence until the whole page is done. Clip *n* is
/// fetched while clip *n-1* plays, which is as close to real time as a local render allows.
///
/// On-device speech remains the fallback for a machine with no VoiceStudio: ``speak`` takes
/// narration and, when the server sent no clips, reads it locally rather than going mute.
@MainActor
final class LectureNarrator: NSObject, ObservableObject, AVAudioPlayerDelegate,
                             AVSpeechSynthesizerDelegate {
    private let synthesizer = AVSpeechSynthesizer()
    private var player: AVAudioPlayer?
    private var queue: [String] = []
    private var pending: String = ""
    private var fetching = false
    private var load: (@MainActor (String) async -> Data?)?
    @Published var speaking = false
    /// True when the page is being read by the Mac rather than by VoiceStudio, so the UI
    /// can say which voice the learner is hearing instead of silently changing it.
    @Published var usingSystemVoice = false
    var onFinish: (() -> Void)?
    /// Called when the whole queue has been heard (or gave up). ``VoiceIO`` uses it to
    /// clear its "speaking" flag; the lecture leaves it nil.
    var onEnd: (() -> Void)?

    override init() {
        super.init()
        synthesizer.delegate = self
    }

    /// Play one page. ``clips`` are artifact paths in order; ``fallback`` is the narration
    /// to read on-device when the server sent none (voice switched off, engine absent).
    func speak(clips: [String], fallback: String,
               load: @escaping @MainActor (String) async -> Data?) {
        stop()
        self.load = load
        currentFallback = fallback
        usingSystemVoice = false
        playedAnyClip = false
        speaking = true
        if clips.isEmpty {
            speakLocally(fallback)
            return
        }
        queue = Array(clips.dropFirst())
        pending = clips[0]
        fetching = true
        fetch(pending)
    }

    /// One fetch at a time. The first clip of a page goes straight to the player; later
    /// ones are staged while the current clip is heard.
    private func fetch(_ path: String) {
        guard let load else { return }
        fetching = true
        Task { [weak self] in
            let data = await load(path)
            await self?.arrived(data)
        }
    }

    private func arrived(_ data: Data?) {
        fetching = false
        guard let data, !data.isEmpty else {
            // A missing clip is only a reason to fall back if no clip has played yet.
            // After the first clip, switching to the Mac's voice changes the teacher
            // mid-sentence; skip the bad clip and keep the rest of the same voice.
            pending = ""
            fetching = false
            if playedAnyClip { nextClip() } else { speakLocally(currentFallback) }
            return
        }
        if player == nil {
            play(data)
            return
        }
        staged = data
    }

    private var currentFallback = ""
    private var staged: Data?
    /// Whether any VoiceStudio clip in this page actually played. Once one has, a later
    /// clip may not silently switch the teacher to the Mac's system voice: that is the
    /// "sometimes female, sometimes male within one reply" defect.
    private var playedAnyClip = false

    private func play(_ data: Data) {
        guard let audio = try? AVAudioPlayer(data: data), audio.duration > 0 else {
            nextClip()
            return
        }
        audio.delegate = self
        audio.prepareToPlay()
        audio.play()
        player = audio
        playedAnyClip = true
        // Fetch the next clip while this one plays, so the page continues without a gap
        // the length of a render.
        if !queue.isEmpty, !fetching {
            pending = queue.removeFirst()
            fetch(pending)
        }
    }

    private func nextClip() {
        player = nil
        if let staged {
            let data = staged
            self.staged = nil
            play(data)
            return
        }
        if !queue.isEmpty || fetching {
            // Still waiting on the next fetch: retry shortly rather than dropping the page.
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: 300_000_000)
                await MainActor.run { self?.nextClip() }
            }
            return
        }
        speaking = false
        onEnd?()
        onFinish?()
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in self.nextClip() }
    }

    private func speakLocally(_ text: String) {
        stop()
        usingSystemVoice = true
        let clean = text.replacingOccurrences(of: "[#*`_]", with: "", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        let speaksChinese = clean.unicodeScalars.contains { $0.value >= 0x4E00 && $0.value <= 0x9FFF }
        var buffer = ""
        for sentence in clean.split(whereSeparator: { ".!?。！？\n".contains($0) }) {
            let piece = String(sentence) + " "
            if buffer.count + piece.count > 900 {
                enqueue(buffer, chinese: speaksChinese)
                buffer = ""
            }
            buffer += piece
        }
        if !buffer.isEmpty { enqueue(buffer, chinese: speaksChinese) }
        speaking = true
    }

    private func enqueue(_ text: String, chinese: Bool) {
        let utterance = AVSpeechUtterance(string: String(text.prefix(1000)))
        utterance.rate = 0.48
        utterance.pitchMultiplier = 1.0
        // `voice = nil` lets the system infer a voice from each utterance. A reply that
        // mixes English text, digits and the odd Chinese word then alternates between
        // installed voices, which learners hear as the teacher changing gender. Pin one
        // resolved voice for the language of the whole page instead.
        utterance.voice = Self.stableVoice(chinese: chinese)
        synthesizer.speak(utterance)
    }

    /// One deterministic on-device voice per language. The ordered identifiers are
    /// macOS defaults, but the language lookup keeps this working on a Mac whose voice
    /// set differs; the fallback is still one voice chosen once, never per sentence.
    private static func stableVoice(chinese: Bool) -> AVSpeechSynthesisVoice? {
        if chinese {
            return AVSpeechSynthesisVoice(language: "zh-CN")
                ?? AVSpeechSynthesisVoice.speechVoices().first { $0.language.hasPrefix("zh") }
        }
        let preferred = ["com.apple.voice.compact.en-US.Samantha",
                         "com.apple.voice.enhanced.en-US.Samantha",
                         "com.apple.voice.premium.en-US.Zoe"]
        for identifier in preferred {
            if let voice = AVSpeechSynthesisVoice(identifier: identifier) { return voice }
        }
        return AVSpeechSynthesisVoice(language: "en-US")
            ?? AVSpeechSynthesisVoice.speechVoices().first { $0.language.hasPrefix("en") }
    }

    func stop() {
        synthesizer.stopSpeaking(at: .immediate)
        player?.stop()
        player = nil
        queue = []
        staged = nil
        fetching = false
        speaking = false
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer,
                                       didFinish utterance: AVSpeechUtterance) {
        Task { @MainActor in
            if !self.synthesizer.isSpeaking {
                self.speaking = false
                self.onFinish?()
            }
        }
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer,
                                       didCancel utterance: AVSpeechUtterance) {
        Task { @MainActor in self.speaking = false }
    }
}

/// The course board has three surfaces, all driven by the same lesson and voice: the
/// drawn board, the generated PPT deck, and a browser for a live class resource. They
/// used to be scattered across the Studio Stage (a second board), a deck button and a
/// web tab — none of which the lecture could reach. One theater, one set of surfaces.
enum LectureSurface: String, CaseIterable, Identifiable {
    case board = "Board", slides = "Slides", browser = "Browser"
    var id: String { rawValue }
}

struct LectureTheater: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    let conceptID: String

    @StateObject private var lecture: LectureStore
    @StateObject private var narrator = LectureNarrator()
    @StateObject private var board: BoardStore
    /// The lecture pauses when the learner talks. One capture pipeline, shared with the
    /// Stage: push-to-talk on macOS, with the same permission guard and on-device ASR.
    @StateObject private var voice = VoiceIO()

    @State private var playing = true
    @State private var elapsed = 0
    @State private var started = false
    @State private var showTranscript = true
    @State private var surface: LectureSurface = .board
    @State private var showSlides = false
    @State private var webURL = ""
    @State private var question = ""
    @State private var asked = ""
    @State private var answer = ""
    @State private var questionBusy = false
    private let tick = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    init(conceptID: String) {
        self.conceptID = conceptID
        let api = AppStore.current?.api
            ?? APIClient(endpoint: UserDefaults.standard.string(forKey: "luminfest.endpoint")
                         ?? "http://127.0.0.1:8765")
        _lecture = StateObject(wrappedValue: LectureStore(api: api))
        _board = StateObject(wrappedValue: BoardStore(api: api))
    }

    var body: some View {
        ZStack {
            Palette.background.ignoresSafeArea()
            VStack(spacing: 0) {
                header
                Divider().overlay(Palette.line)
                // The theater used to demand 1150 pt while the window could be ~900 pt.
                // SwiftUI wrapped the prose at the *demanded* width and then clipped it
                // at the real edge, so each line lost its last few words ("accep", "r").
                // Size the board from the width actually available and let the slide
                // pane take the rest; text then wraps where the learner can read it.
                GeometryReader { geo in
                    HStack(spacing: 0) {
                        slidePane.frame(minWidth: 0, maxWidth: .infinity)
                        Divider().overlay(Palette.line)
                        courseBoardPane.frame(width: max(300, min(470, geo.size.width * 0.42)))
                    }
                }
                Divider().overlay(Palette.line)
                footer
            }
        }
        .frame(minWidth: 760, minHeight: 640)
        .sheet(isPresented: $showSlides) {
            NarratedDeckView().environmentObject(store)
        }
        .task {
            voice.onFinal = { text in
                Task { await self.ask(text) }
            }
            guard !started else { return }
            started = true
            await begin()
        }
        .onReceive(tick) { _ in advanceClock() }
        .onDisappear { narrator.stop() }
    }

    // MARK: - chrome

    private var header: some View {
        HStack(spacing: 14) {
            VStack(alignment: .leading, spacing: 3) {
                Eyebrow(text: "AUTO LECTURE · 45 MIN")
                Text(lecture.plan?.title ?? (lecture.error.isEmpty ? "Compiling the lecture…" : "Lecture unavailable"))
                    .font(.system(size: 20, weight: .semibold))
                    .lineLimit(1)
            }
            Spacer()
            if let plan = lecture.plan, plan.source == "deterministic-fallback" {
                Tag(text: "NO MODEL", color: Palette.peachDeep.opacity(0.16))
                    .help(plan.modelReason.isEmpty
                          ? "The configured model did not answer; this page is the authored fallback storyboard."
                          : "The configured model did not answer: \(plan.modelReason). This page is the authored fallback storyboard.")
                    .accessibilityIdentifier("lecture.source")
            }
            if let segment = lecture.segment {
                Tag(text: "PAGE \(segment.index) / \(lecture.plan?.segments.count ?? 0)",
                    color: Palette.accentTeal.soft)
            }
            Text(timeText(currentSeconds) + " / " + timeText(lecture.plan?.totalSeconds ?? 2700))
                .font(.system(size: 12, design: .monospaced))
                .foregroundStyle(Palette.secondary)
            Picker("", selection: $surface) {
                ForEach(LectureSurface.allCases) { Text($0.rawValue).tag($0) }
            }.pickerStyle(.segmented).frame(width: 230)
                .accessibilityIdentifier("lecture.surface")
            Button { narrator.stop(); dismiss() } label: {
                Image(systemName: "xmark").font(.system(size: 12, weight: .semibold))
                    .padding(8).background(Palette.muted, in: Circle())
            }
            .buttonStyle(.plain)
            .help("End the lecture")
            .accessibilityIdentifier("lecture.close")
        }
        .padding(.horizontal, 26)
        .padding(.vertical, 16)
    }

    private var footer: some View {
        VStack(spacing: 10) {
            ProgressView(value: Double(currentSeconds),
                         total: Double(max(1, lecture.plan?.totalSeconds ?? 2700)))
                .tint(Palette.forest)
            HStack(spacing: 12) {
                Button { previous() } label: { Image(systemName: "backward.end.fill") }
                    .buttonStyle(.borderless).disabled(lecture.index == 0)
                    .help("Previous segment")
                Button { togglePlay() } label: {
                    Image(systemName: playing ? "pause.fill" : "play.fill")
                        .font(.system(size: 16))
                        .frame(width: 34, height: 34)
                        .background(Palette.forest, in: Circle())
                        .foregroundStyle(.white)
                }
                .buttonStyle(.plain)
                .help(playing ? "Pause" : "Resume")
                Button { next() } label: { Image(systemName: "forward.end.fill") }
                    .buttonStyle(.borderless)
                    .disabled(lecture.index + 1 >= (lecture.plan?.segments.count ?? 0))
                    .help("Next segment")
                Button("Restart") { restart() }
                    .buttonStyle(LuminfestButtonStyle(primary: false, compact: true))
                Spacer()
                // Say which teacher the learner is actually hearing. A silent swap
                // from VoiceStudio to the Mac's synthesiser is what made the lecture
                // sound like a different, inferior voice with no explanation.
                if !lecture.speechClips.isEmpty {
                    Tag(text: "VOICESTUDIO", color: Palette.accentTeal.soft)
                        .help("This page is spoken by the configured VoiceStudio engine.")
                } else {
                    Tag(text: "MAC VOICE", color: Palette.peachDeep.opacity(0.16))
                        .help(lecture.speechReason.isEmpty
                              ? "VoiceStudio sent no clips; this page is read on-device."
                              : lecture.speechReason)
                }
                if isPause {
                    Text("Pause — say it back in your own words")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Palette.forest)
                } else if let segment = lecture.segment {
                    Text("\(segment.title) · \(remainingText)")
                        .font(.system(size: 12))
                        .foregroundStyle(Palette.secondary)
                        .lineLimit(1)
                }
                if !lecture.error.isEmpty {
                    Text(lecture.error).font(.system(size: 11))
                        .foregroundStyle(Palette.peachDeep).lineLimit(2)
                }
            }
            .padding(.horizontal, 26)
        }
        .padding(.vertical, 14)
    }

    // MARK: - slide

    private var slidePane: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let segment = lecture.segment {
                    Text(segment.title)
                        .font(.system(size: 34, weight: .semibold, design: .rounded))
                        .tracking(-0.9)
                    if !segment.bullets.isEmpty {
                        VStack(alignment: .leading, spacing: 9) {
                            ForEach(Array(segment.bullets.enumerated()), id: \.offset) { _, bullet in
                                HStack(alignment: .top, spacing: 9) {
                                    Circle().fill(Palette.forest).frame(width: 6, height: 6)
                                        .padding(.top, 7)
                                    Text(bullet).font(.system(size: 16))
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }
                    }
                    LectureMediaView(media: lecture.media)
                    if isPause {
                        Card(color: Palette.sage) {
                            VStack(alignment: .leading, spacing: 8) {
                                Eyebrow(text: "YOUR TURN")
                                Text("Say the last idea back in one sentence, out loud. Then let the lecture continue.")
                                    .font(.system(size: 13)).lineSpacing(4)
                                HStack(spacing: 10) {
                                    Text("\(max(0, segment.duration - elapsed))s")
                                        .font(.system(size: 12, design: .monospaced))
                                        .foregroundStyle(Palette.secondary)
                                    Button("Continue now") { next() }
                                        .buttonStyle(LuminfestButtonStyle(primary: false, compact: true))
                                }
                            }
                        }
                    }
                    if showTranscript {
                        Card {
                            VStack(alignment: .leading, spacing: 8) {
                                HStack {
                                    Eyebrow(text: "WHAT THE LECTURER IS SAYING")
                                    Spacer()
                                    Button(showTranscript ? "Hide" : "Show") { showTranscript.toggle() }
                                        .buttonStyle(.plain).font(.system(size: 11))
                                }
                                Text(segment.narration)
                                    .font(.system(size: 13)).lineSpacing(5)
                                    .foregroundStyle(Palette.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .textSelection(.enabled)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                    // A compiled lecture is still a lesson: the learner must be able to
                    // say something back. This was the missing half of "AUTO LECTURE" --
                    // the pause told them to speak, but there was no microphone anywhere.
                    Card(color: Palette.surfaceSubtle) {
                        VStack(alignment: .leading, spacing: 9) {
                            HStack {
                                Eyebrow(text: "ASK THE LECTURER")
                                Spacer()
                                if questionBusy { ProgressView().controlSize(.small) }
                            }
                            HStack(spacing: 8) {
                                Button {
                                    narrator.stop()
                                    playing = false
                                    voice.toggle()
                                } label: {
                                    Image(systemName: voice.listening ? "mic.fill" : "mic")
                                    Text(voice.listening ? "Stop" : "Speak")
                                }
                                .buttonStyle(LuminfestButtonStyle(primary: voice.listening, compact: true))
                                .help("Ask out loud. The lecture pauses while you speak.")
                                .accessibilityIdentifier("lecture.ask.mic")
                                TextField("Or type a question…", text: $question)
                                    .textFieldStyle(.roundedBorder)
                                    .onSubmit { Task { await ask(question) } }
                                    .accessibilityIdentifier("lecture.ask.text")
                                Button("Send") { Task { await ask(question) } }
                                    .buttonStyle(LuminfestButtonStyle(primary: false, compact: true))
                                    .disabled(question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                              || questionBusy)
                                    .accessibilityIdentifier("lecture.ask.send")
                            }
                            if voice.listening && !voice.transcript.isEmpty {
                                Text("You: \(voice.transcript)")
                                    .font(.system(size: 12)).foregroundStyle(Palette.secondary)
                            } else if !voice.status.isEmpty {
                                Text(voice.status)
                                    .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if !asked.isEmpty {
                                Text("You: \(asked)")
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(Palette.forest)
                            }
                            if !answer.isEmpty {
                                Text(answer)
                                    .font(.system(size: 12)).lineSpacing(4)
                                    .foregroundStyle(Palette.secondary)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if !playing {
                                Button("Resume lecture") {
                                    playing = true
                                    if let current = lecture.segment { speakPage(current) }
                                }
                                .buttonStyle(LuminfestButtonStyle(primary: false, compact: true))
                            }
                        }
                    }
                } else if !lecture.error.isEmpty {
                    // A refused compile is an answer, not a spinner. The old view drew
                    // ProgressView() unconditionally here, so a 25 s client timeout on a
                    // 42 s compile read as a lecture that would never start.
                    VStack(alignment: .leading, spacing: 12) {
                        Image(systemName: "exclamationmark.triangle")
                            .font(.system(size: 26)).foregroundStyle(Palette.peachDeep)
                        Text("The lecture could not be compiled").font(.system(size: 18, weight: .semibold))
                        Text(lecture.error)
                            .font(.system(size: 12)).foregroundStyle(Palette.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        HStack(spacing: 10) {
                            Button("Try again") { Task { await begin() } }
                                .buttonStyle(LuminfestButtonStyle(compact: true))
                            Button("Back to lesson") { narrator.stop(); dismiss() }
                                .buttonStyle(LuminfestButtonStyle(primary: false, compact: true))
                        }
                    }
                    .padding(24)
                    .frame(maxWidth: .infinity, minHeight: 360, alignment: .leading)
                } else {
                    VStack(spacing: 16) {
                        ProgressView()
                        Text("Compiling a 45-minute lecture…")
                            .font(.system(size: 13)).foregroundStyle(Palette.secondary)
                    }
                    .frame(maxWidth: .infinity, minHeight: 360)
                }
            }
            .padding(28)
        }
    }

    /// The one course board. Board is the drawn page; Slides is the real generated
    /// PPT deck; Browser is a live class page. All three belong to the lecture, so the
    /// teacher never has to leave the theater to present with a different medium.
    private var courseBoardPane: some View {
        VStack(spacing: 0) {
            HStack {
                Eyebrow(text: surface == .board
                        ? "WHITEBOARD · PAGE \(lecture.index + 1)"
                        : surface == .slides ? "GENERATED SLIDES" : "BROWSER")
                Spacer()
                if surface == .board && lecture.boardVersion > 0 {
                    Text("v\(lecture.boardVersion)").font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(Palette.tertiary)
                }
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            switch surface {
            case .board:
                BoardEditor(board: board, conceptID: conceptID)
                    .id(lecture.boardID)
            case .slides:
                lectureSlides
            case .browser:
                lectureBrowser
            }
        }
        .background(Palette.surfaceSubtle)
    }

    /// The generated deck is a real artifact in the AppStore. If none has been built
    /// yet, build it here; opening it presents the full playback view (`NarratedDeckView`)
    /// rather than reimplementing slide rendering inside the theatre.
    private var lectureSlides: some View {
        VStack(alignment: .leading, spacing: 12) {
            Spacer()
            Image(systemName: "film.stack").font(.system(size: 28)).foregroundStyle(Palette.forest)
            Text(store.deckData["slides"].array.isEmpty
                 ? "No deck has been generated for this concept yet."
                 : "\(store.deckData["slides"].array.count) slides ready.")
                .font(.system(size: 13, weight: .medium))
            Text("The deck is built from this lesson, with one narrator and editable PPTX slides. It opens as a presentation surface; the board stays on the page you left.")
                .font(.system(size: 10)).foregroundStyle(Palette.secondary)
                .multilineTextAlignment(.center)
            HStack(spacing: 8) {
                Button { store.run { await store.buildDeck() } } label: {
                    Label(store.deckBusy ? "Assembling…" : "Build deck", systemImage: "wand.and.stars")
                }.buttonStyle(LuminfestButtonStyle(primary: false, compact: true)).disabled(store.deckBusy)
                Button {
                    // Present from the theater: it is already a sheet, so a second
                    // sheet must be local rather than the Studio's `showDeck` binding.
                    if store.deckData["slides"].array.isEmpty {
                        store.run { await store.buildDeck(); showSlides = true }
                    } else {
                        showSlides = true
                    }
                } label: { Label("Present slides", systemImage: "play.rectangle") }
                    .buttonStyle(LuminfestButtonStyle(primary: true, compact: true))
            }
            Spacer()
        }.padding(20).frame(maxWidth: .infinity)
    }

    /// A browser inside the course board: a class resource can be opened without
    /// leaving the lecture or losing the board page the teacher was drawing on.
    private var lectureBrowser: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                TextField("https://…", text: $webURL)
                    .textFieldStyle(.roundedBorder).font(.system(size: 11))
                    .onSubmit { openBrowser() }
                Button("Go") { openBrowser() }
                    .buttonStyle(LuminfestButtonStyle(primary: false, compact: true))
            }
            if let url = URL(string: webURL), !webURL.isEmpty {
                StageWebView(url: url).frame(minHeight: 320)
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Palette.line))
                    .clipShape(RoundedRectangle(cornerRadius: 10))
            } else {
                Spacer()
                Image(systemName: "globe").font(.system(size: 28)).foregroundStyle(Palette.tertiary)
                Text("Open a page for the class here. Speech and the board keep running while it is shown.")
                    .font(.system(size: 10)).foregroundStyle(Palette.secondary)
                    .multilineTextAlignment(.center)
                Spacer()
            }
        }.padding(12)
    }

    private func openBrowser() {
        let raw = webURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return }
        if !raw.hasPrefix("http://") && !raw.hasPrefix("https://") { webURL = "https://" + raw }
    }

    // MARK: - playback

    private var currentSeconds: Int {
        guard let plan = lecture.plan, lecture.index < plan.segments.count else { return 0 }
        let before = plan.segments.prefix(lecture.index).reduce(0) { $0 + $1.duration }
        return before + min(elapsed, plan.segments[lecture.index].duration)
    }

    private var isPause: Bool {
        guard let segment = lecture.segment else { return false }
        return elapsed >= segment.speech && elapsed < segment.duration
    }

    private var remainingText: String {
        guard let segment = lecture.segment else { return "" }
        return "\(max(0, segment.duration - elapsed))s left"
    }

    private func begin() async {
        await lecture.start(conceptID: conceptID)
        guard lecture.plan != nil else { return }
        if !lecture.boardID.isEmpty { await board.loadExisting(lecture.boardID) }
        play(0)
    }

    private func play(_ wanted: Int) {
        guard let plan = lecture.plan, wanted >= 0, wanted < plan.segments.count else { return }
        elapsed = 0
        playing = true
        Task {
            await lecture.load(index: wanted, conceptID: conceptID)
            if !lecture.boardID.isEmpty { await board.loadExisting(lecture.boardID) }
            if let segment = lecture.segment {
                speakPage(segment)
            }
        }
    }

    private func advanceClock() {
        guard playing, let segment = lecture.segment else { return }
        elapsed += 1
        if elapsed >= segment.duration {
            next()
        }
    }

    private func next() {
        guard let plan = lecture.plan else { return }
        if lecture.index + 1 < plan.segments.count {
            play(lecture.index + 1)
        } else {
            playing = false
            narrator.stop()
        }
    }

    private func previous() {
        guard lecture.index > 0 else { return }
        play(lecture.index - 1)
    }

    private func togglePlay() {
        if playing {
            playing = false
            narrator.stop()
        } else {
            playing = true
            if let segment = lecture.segment { speakPage(segment) }
        }
    }

    private func restart() {
        narrator.stop()
        play(0)
    }

    /// Speak this page in the tutor's voice when the server queued clips for it, and in
    /// the Mac's own voice only when it did not. The route is the same artifact path the
    /// tutor's replies come from, so both surfaces are heard in one voice.
    private func speakPage(_ segment: LectureSegment) {
        let api = store.api
        narrator.speak(clips: lecture.speechClips, fallback: segment.narration) { path in
            try? await api.artifact(path)
        }
    }

    /// Send one spoken or typed question to the same tutor the Stage uses. The lecture
    /// stops talking first: barge-in that only stops the Mac's synthesiser but leaves the
    /// clip queue running would have the teacher talking over the learner's question.
    private func ask(_ raw: String) async {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !questionBusy else { return }
        asked = text
        answer = ""
        question = ""
        questionBusy = true
        narrator.stop()
        playing = false
        defer { questionBusy = false }
        await store.sendMessage(text)
        let last = store.messages.last(where: { $0["role"].string != "user" })
        answer = last?.text("content",
                            fallback: last?.text("message", fallback: "") ?? "") ?? ""
        if !answer.isEmpty { voice.speakThroughVoiceStudio(answer) }
    }

    private func timeText(_ seconds: Int) -> String {
        let value = max(0, seconds)
        return String(format: "%d:%02d", value / 60, value % 60)
    }
}

/// One segment's visual. A local cleared image is rendered from the authenticated byte
/// endpoint; a reference is shown as a remote thumbnail with its licence and source link,
/// never as if it had been copied into the lesson.
struct LectureMediaView: View {
    @EnvironmentObject var store: AppStore
    let media: JSON

    var body: some View {
        let kind = media["kind"].string
        if kind == "image" {
            DeckPhotograph(visual: media, height: 280)
        } else if kind == "video" {
            videoCard
        } else if kind == "image_reference" {
            referenceCard
        } else if kind == "video_reference" {
            note(media["note"].string.isEmpty
                 ? "No verified video is curated for this segment."
                 : media["note"].string)
        }
    }

    private var videoCard: some View {
        let raw = media["embed_url"].string.isEmpty ? media["watch_url"].string : media["embed_url"].string
        let autoplay = raw.contains("?") ? raw + "&autoplay=1&mute=1&rel=0"
                                         : raw + "?autoplay=1&mute=1&rel=0"
        return VStack(alignment: .leading, spacing: 6) {
            if let url = URL(string: autoplay), !raw.isEmpty {
                StageWebView(url: url)
                    .frame(height: 300)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            } else {
                note("No embeddable video was returned for this segment.")
            }
            if !media["title"].string.isEmpty {
                Text(media["title"].string + (media["channel"].string.isEmpty
                     ? "" : " · " + media["channel"].string))
                    .font(.system(size: 11)).foregroundStyle(Palette.secondary).lineLimit(2)
            }
        }
    }

    private var referenceCard: some View {
        let rows = media["references"].array
        return VStack(alignment: .leading, spacing: 10) {
            if let first = rows.first, !first["thumb_url"].string.isEmpty,
               let url = URL(string: first["thumb_url"].string) {
                AsyncImage(url: url) { phase in
                    if case .success(let image) = phase {
                        image.resizable().scaledToFill().frame(height: 250)
                            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    } else {
                        RoundedRectangle(cornerRadius: 14).fill(Palette.muted)
                            .frame(height: 250)
                            .overlay(ProgressView().controlSize(.small))
                    }
                }
            }
            ForEach(Array(rows.prefix(3).enumerated()), id: \.offset) { _, row in
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: "photo").foregroundStyle(Palette.forest)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(row["title"].string).font(.system(size: 12, weight: .medium)).lineLimit(2)
                        Text([row["source"].string, row["licence"].string]
                             .filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.system(size: 10)).foregroundStyle(Palette.secondary)
                    }
                    Spacer()
                    if let url = URL(string: row["url"].string), !row["url"].string.isEmpty {
                        Link("Source", destination: url).font(.system(size: 11))
                    }
                }
            }
            if rows.isEmpty {
                note(media["note"].string.isEmpty
                     ? "No image passed the licence, size and relevance gates."
                     : media["note"].string)
            } else {
                Text("References only: these are linked to their source, not copied into the lesson.")
                    .font(.system(size: 10)).foregroundStyle(Palette.tertiary)
            }
        }
    }

    private func note(_ text: String) -> some View {
        Label(text, systemImage: "info.circle")
            .font(.system(size: 11)).foregroundStyle(Palette.secondary)
            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.muted, in: RoundedRectangle(cornerRadius: 12))
    }
}
