import Foundation

extension AppStore {
    /// The concept a tutor turn is scoped to, even when no lesson has been opened.
    ///
    /// Asking the teacher is a conversation, not a lesson-only feature: a learner on
    /// Today must be able to speak a question and get an answer. When nothing is
    /// selected, use the first concept of the active course so the turn still has
    /// real curriculum context. `general` is the last resort for an account whose
    /// course has no concepts yet — the backend accepts it as an unscoped turn.
    var chatConceptID: String {
        if !selectedConcept.isEmpty { return selectedConcept }
        if let first = curriculum["concepts"].array.first {
            let id = first["id"].string
            if !id.isEmpty { return id }
        }
        if let first = graph["concepts"].array.first {
            let id = first["id"].string
            if !id.isEmpty { return id }
        }
        return "general"
    }

    func loadChat() async {
        let id = chatConceptID, version = epoch
        // The header lives outside the transcript. Refresh it here too so a config
        // change made in Settings is reflected the next time the learner opens chat,
        // without waiting for a full app refresh.
        await load("/settings/model-config") { self.modelStatus = $0 }
        // No selected lesson: there is no stored conversation to replay, and asking
        // the backend for a 'general' history would turn an empty state into an error.
        guard !id.isEmpty, id != "general" else { messages = []; chatMedia = []; return }
        do {
            let result = try await api.json("/chat", query: [URLQueryItem(name: "concept_id", value: id)])
            guard version == epoch, id == chatConceptID, authenticated else { return }
            messages = result["messages"].isNull ? result.array : result["messages"].array
            chatMedia = []
        } catch { if epoch == version && id == chatConceptID { record(error) } }
    }
    func sendMessage(_ text: String) async {
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, !chatBusy else { return }
        // Asking is the clearest evidence there is that the learner is here; without this
        // the interval check would keep asking the server about someone who is talking.
        noteLearnerAction()
        let version = epoch, id = chatConceptID
        chatBusy = true
        chatActivities = []
        speechStatus = ""
        speech.stop()
        defer { if epoch == version { chatBusy = false } }
        do {
            // The agentic turn: the tutor runs the full tool loop (curriculum lookups,
            // licence-cleared image search, workspace, ...) and the response carries the
            // media it surfaced, so the chat can show real pictures instead of prose-only.
            //
            // `board_id` names the Stage's shared whiteboard for this concept, which is
            // what tells the tutor it has a board to draw on; without it the draw-aloud
            // section of its instructions never fires and the lesson stays text.
            var request: [String: Any] = ["message": text, "developer_mode": false,
                                          "context": ["concept_id": id, "role": "learner",
                                                      "board_id": "wb-\(id)"],
                                          "speak": speakEnabled,
                                          // Resolved on this Mac, not stored on the account.
                                          // Both /agent/stream and the /agent/chat fallback
                                          // take the same body, so one selection covers both.
                                          "voice": effectiveVoice,
                                          "tone": effectiveTone]
            if !teacherStyleProfile.isEmpty { request["teacher_profile"] = teacherStyleProfile }

            // The streamed turn first: each event arrives as the loop produces it, so the
            // activity chips are live rather than a finished trace. `/agent/chat` is the
            // fallback for a backend without the SSE route - same reply, no live chips.
            var reply = ""
            var reason = ""
            var speechDescriptor: JSON = .null
            // A declared fallback from a turn that could not answer: it carries the
            // reason and the learner's next action. It is deliberately not `reply` -
            // showing it as an assistant message would turn a status notice into a
            // fabricated answer.
            var notice: JSON = .null
            var events: [JSON] = []
            // Declarative interactives declared by this turn. They travel on the
            // assistant message so the chat can render them inline; the learner's
            // input state is later posted to /interactive/evidence by the view.
            var interactive: [JSON] = []
            // Who actually answered. The backend puts the resolved answerer on turn_end;
            // a hardcoded "grounded tutor" caption made model replies look degraded.
            var answerer = ""
            var groundedOffline = false
            var streamed = false
            var sawTurnEnd = false
            do {
                for try await event in api.serverEvents("/agent/stream", body: request) {
                    guard epoch == version, id == chatConceptID else { return }
                    events.append(event.payload)
                    switch event.name {
                    case "tool_call":
                        let label = event.payload["label"].string
                        if !label.isEmpty {
                            chatActivities.append(ChatActivity(id: event.payload["id"].string,
                                                               label: label, state: .running))
                        }
                    case "tool_result":
                        if let index = chatActivities.lastIndex(where: { $0.id == event.payload["id"].string }) {
                            chatActivities[index].state = event.payload["ok"].bool ? .done : .failed
                        }
                    case "message_delta":
                        reply += event.payload["text"].string
                    case "turn_end":
                        sawTurnEnd = true
                        reason = event.payload["reason"].string
                        speechDescriptor = event.payload["speech"]
                        notice = event.payload["notice"]
                        interactive = event.payload["interactive"].array
                        answerer = event.payload["answered_by"].string
                        if answerer.isEmpty { answerer = event.payload["provider"].string }
                        groundedOffline = event.payload["grounded_offline"].bool
                    default:
                        break
                    }
                }
                // A stream that ends before `turn_end` is a truncated turn, not a
                // finished one. Treating it as complete produced the empty bubble with
                // "finish_reason: unknown"; the JSON route still holds the answer.
                streamed = sawTurnEnd && !reply.isEmpty
            } catch {
                // A backend without `/agent/stream`, or a connection that dropped
                // mid-turn. The JSON route carries the same answer, so fall through to
                // it rather than reporting a failure the learner does not have.
            }
            if !streamed {
                let result = try await api.json("/agent/chat", method: "POST", body: request, timeout: 300)
                guard epoch == version, id == chatConceptID else { return }
                reply = result["message"].string
                reason = result["finish_reason"].string
                speechDescriptor = result["speech"]
                notice = result["notice"]
                interactive = result["interactive"].array
                answerer = result["answered_by"].string
                if answerer.isEmpty { answerer = result["provider"].string }
                groundedOffline = result["grounded_offline"].bool
                events = result["events"].array
                for event in events {
                    switch event["type"].string {
                    case "tool_call":
                        let label = event["label"].string
                        if !label.isEmpty {
                            chatActivities.append(ChatActivity(id: event["id"].string,
                                                               label: label, state: .running))
                        }
                    case "tool_result":
                        if let index = chatActivities.lastIndex(where: { $0.id == event["id"].string }) {
                            chatActivities[index].state = event["ok"].bool ? .done : .failed
                        }
                    default:
                        break
                    }
                }
            }
            guard epoch == version, id == chatConceptID else { return }
            messages.append(try JSON.make(["role": "user", "content": text]))
            if !reply.isEmpty {
                // Built as a JSON object directly (rather than JSON.make) because the
                // interactive declarations are already `JSON` values, which are not
                // JSONSerialization-compatible `Any` inputs to JSON.make.
                var assistant: [String: JSON] = ["role": .string("assistant"),
                                                 "content": .string(reply),
                                                 "provider": .string(answerer),
                                                 "grounded_offline": .bool(groundedOffline)]
                if !interactive.isEmpty { assistant["interactive"] = .array(interactive) }
                messages.append(.object(assistant))
            }
            // The media the tutor's own tools surfaced, read off the turn's events.
            // Taken from the events rather than a second search: what the trace says the
            // tutor found is what the learner should be shown, and re-searching would
            // produce a different list than the one the reply is grounded in.
            chatMedia = mediaFromTurnEvents(events)
            if reply.isEmpty && reason != "completed" {
                let why = notice["reason"].string
                let next = notice["next_action"].string
                let detail: String
                if !why.isEmpty {
                    detail = "\(why)\n\(next)"
                } else if reason.isEmpty {
                    detail = "The tutor returned no answer and the server sent no reason. Try again; if it repeats, check the Language model setting."
                } else {
                    detail = "The tutor turn finished without a reply (finish_reason: \(reason)). Try again in a moment."
                }
                record(AppFailure(message: detail, status: nil))
            }
            connected = true
            if !speechDescriptor.isNull { playSpeech(speechDescriptor, version: version) }
        } catch { if epoch == version { record(error) } }
    }

    /// Record one evidence frame for a declared interactive.
    ///
    /// Only the learner's raw input state is sent - never the spec, readouts or
    /// feedback. The backend re-evaluates the frame against the artifact's own spec,
    /// so the authority for recorded evidence stays there. Values are narrowed to
    /// JSONSerialization-compatible scalars (numbers and strings) before they reach
    /// `api.json`; anything else is dropped rather than risking a serialization crash.
    /// A failed frame is a side-channel error, not a failed tutor turn, so it never
    /// appends a message or fabricates a reply.
    func recordInteractiveEvidence(artifactID: String, state: [String: JSON]) async {
        let version = epoch
        guard !artifactID.isEmpty else { return }
        do {
            _ = try await api.json("/interactive/evidence", method: "POST",
                                   body: ["artifact_id": artifactID,
                                          "state": Self.evidenceState(state)])
        } catch {
            // Epoch changes mean the learner signed out / switched concepts; a frame
            // from the old session is stale and must be dropped silently.
            if epoch == version { record(error) }
        }
    }

    /// Narrow learner input state to JSONSerialization-compatible scalars. Only
    /// numbers and strings are valid evidence values; nested/other JSON is dropped
    /// so `api.json` can always serialize the body.
    nonisolated static func evidenceState(_ state: [String: JSON]) -> [String: Any] {
        var out: [String: Any] = [:]
        for (key, value) in state {
            switch value {
            case .number(let n): out[key] = n
            case .string(let s): out[key] = s
            default: break
            }
        }
        return out
    }

    /// The licence-cleared media a turn surfaced, from its own event trace.
    ///
    /// Two shapes arrive: ``image_search`` returns an ``images`` list of embed-posture
    /// URLs, and ``find_image`` returns one ``asset`` this instance already downloaded.
    /// Both are rendered from the trace so the grid can never show a picture the tutor
    /// did not actually find.
    private func mediaFromTurnEvents(_ events: [JSON]) -> [[String: String]] {
        var out: [[String: String]] = []
        var seen = Set<String>()
        for event in events where event["type"].string == "tool_result" && event["ok"].bool {
            let inner = event["data"]["data"]
            guard !inner.isNull else { continue }
            for candidate in inner["images"].array {
                let url = candidate["thumb_url"].string.isEmpty ? candidate["file_url"].string : candidate["thumb_url"].string
                guard !url.isEmpty, !seen.contains(url) else { continue }
                seen.insert(url)
                out.append(["thumb_url": url, "title": candidate["title"].string,
                            "licence": candidate["licence"].string,
                            "source_page": candidate["landing_page_url"].string])
            }
            let asset = inner["asset"]
            if !asset.isNull, !asset["title"].isNull {
                let url = asset["file_url"].string
                guard !url.isEmpty, !seen.contains(url) else { continue }
                seen.insert(url)
                out.append(["thumb_url": url, "title": asset["title"].string,
                            "licence": asset["licence_code"].string,
                            "source_page": asset["landing_page_url"].string])
            }
        }
        return Array(out.prefix(8))
    }

    /// Speak the tutor's reply through the local VoiceStudio backend.
    ///
    /// The clip is rendered off the request path - a local synthesis costs 20-40 s for a
    /// paragraph, and a learner must not wait that long to read the answer - so the
    /// descriptor usually says ``pending`` and this polls until the bytes exist. A
    /// refusal (voice output switched off, an engine that is not running) is reported
    /// with the server's own sentence rather than silently doing nothing.
    /// `internal`, not `private`: the silent supervisor in `AppStore.swift` speaks a notice
    /// through the same path. See ADR-0003, "access-level changes".
    func playSpeech(_ descriptor: JSON, version: UUID) {
        let url = descriptor["url"].string
        guard !url.isEmpty else { return }
        switch descriptor["state"].string {
        case "ready":
            loadAndSpeak(url, version: version)
        case "unavailable", "failed":
            speechStatus = descriptor["reason"].string
        default:
            speechStatus = "Preparing the tutor's voice…"
            Task { [weak self] in
                guard let self else { return }
                for _ in 0..<120 {           // up to ~60 s, one poll every half second
                    if self.epoch != version { return }
                    if let data = try? await self.api.artifact(url), !data.isEmpty {
                        self.speechStatus = ""
                        self.speech.play(data)
                        return
                    }
                    try? await Task.sleep(nanoseconds: 500_000_000)
                }
                self.speechStatus = "The tutor's voice did not finish rendering."
            }
        }
    }

    private func loadAndSpeak(_ url: String, version: UUID) {
        Task { [weak self] in
            guard let self else { return }
            guard let data = try? await self.api.artifact(url), !data.isEmpty else {
                if self.epoch == version { self.speechStatus = "The recording could not be read." }
                return
            }
            if self.epoch == version { self.speech.play(data) }
        }
    }
}
