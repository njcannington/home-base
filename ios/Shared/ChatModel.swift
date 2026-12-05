import Foundation
import Observation

/// One thing shown in a conversation.
struct Bubble: Identifiable, Equatable {
    enum Kind: Equatable {
        case user(String)
        /// A photo the person sent: its bytes when just sent from this device,
        /// or its id on the server when the conversation was reopened.
        case photo(imageID: Int?, data: Data?)
        case sidney(String)
        /// A tool SidneyBot used. status: done | error | pending | approved | declined
        case tool(callID: Int?, name: String, input: String, status: String, canDecide: Bool)
    }

    let id = UUID()
    var kind: Kind
}

/// The state behind one conversation screen, on the phone, iPad or watch.
///
/// Keeping this apart from the view means the view only draws; everything
/// that talks to the server or changes the conversation lives here.
@MainActor
@Observable
final class ChatModel {
    private(set) var threadID: Int?
    private(set) var title = "New chat"
    private(set) var bubbles: [Bubble] = []
    private(set) var isWorking = false
    var errorText: String?

    /// Called once a new conversation has an id, so the list can refresh.
    var onThreadStarted: ((Int) -> Void)?

    /// Where SidneyBot's reply is being written as it streams in.
    private var replyIndex: Int?

    init(threadID: Int?) {
        self.threadID = threadID
    }

    func load(using app: AppModel) async {
        guard let threadID, let client = app.client else { return }
        do {
            let detail = try await client.thread(threadID)
            title = detail.title
            bubbles = detail.items.compactMap(Self.bubble(from:))
        } catch {
            errorText = app.handle(error)
        }
    }

    /// `photos`: JPEG data, already shrunk (PhotoShrinker on the phone).
    func send(_ text: String, photos: [Data] = [], using app: AppModel) async {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty || !photos.isEmpty, !isWorking, let client = app.client else { return }
        for photo in photos {
            bubbles.append(Bubble(kind: .photo(imageID: nil, data: photo)))
        }
        if !text.isEmpty { bubbles.append(Bubble(kind: .user(text))) }
        await run(client.chat(threadID: threadID, text: text, photos: photos), app: app)
    }

    func decide(callID: Int, approve: Bool, using app: AppModel) async {
        guard !isWorking, let client = app.client else { return }
        await run(client.decide(callID: callID, approve: approve), app: app)
    }

    /// Reads a streamed reply and turns each event into a change on screen.
    private func run(_ events: AsyncThrowingStream<ChatEvent, Error>, app: AppModel) async {
        isWorking = true
        errorText = nil
        replyIndex = nil
        // `defer` runs when the function ends, however it ends.
        defer { isWorking = false }
        do {
            for try await event in events {
                apply(event)
            }
        } catch {
            errorText = app.handle(error)
        }
    }

    private func apply(_ event: ChatEvent) {
        switch event {
        case .thread(let id):
            threadID = id
            onThreadStarted?(id)
        case .text(let piece):
            appendReply(piece)
        case .retry:
            // A bigger model is redoing the answer: drop what's shown so far.
            if let replyIndex { bubbles.remove(at: replyIndex) }
            replyIndex = nil
        case .done(let full):
            if let replyIndex {
                bubbles[replyIndex].kind = .sidney(full)
            } else if !full.isEmpty {
                bubbles.append(Bubble(kind: .sidney(full)))
            }
            replyIndex = nil
        case .tool(let callID, let name, let status):
            replyIndex = nil   // text after a tool is a new bubble
            if let i = bubbles.firstIndex(where: { $0.callID == callID }),
               case .tool(_, _, let input, _, _) = bubbles[i].kind {
                bubbles[i].kind = .tool(callID: callID, name: name, input: input, status: status,
                                        canDecide: false)
            } else {
                bubbles.append(Bubble(kind: .tool(callID: callID, name: name, input: "",
                                                  status: status, canDecide: false)))
            }
        case .approval(let callID, let name, let input, let canDecide):
            replyIndex = nil
            bubbles.append(Bubble(kind: .tool(callID: callID, name: name, input: input.summary,
                                              status: "pending", canDecide: canDecide)))
        case .error(let message):
            errorText = message
        case .waiting, .unknown:
            break
        }
    }

    private func appendReply(_ piece: String) {
        if let replyIndex, case .sidney(let sofar) = bubbles[replyIndex].kind {
            bubbles[replyIndex].kind = .sidney(sofar + piece)
        } else {
            bubbles.append(Bubble(kind: .sidney(piece)))
            replyIndex = bubbles.count - 1
        }
    }

    private static func bubble(from item: ThreadItem) -> Bubble? {
        switch item.role {
        case "user":
            if let imageID = item.imageId {
                return Bubble(kind: .photo(imageID: imageID, data: nil))
            }
            return item.text.map { Bubble(kind: .user($0)) }
        case "assistant":
            return item.text.map { Bubble(kind: .sidney($0)) }
        case "tool":
            return Bubble(kind: .tool(callID: item.callId, name: item.name ?? "tool",
                                      input: item.input?.summary ?? "",
                                      status: item.status ?? "done",
                                      canDecide: item.canDecide ?? false))
        default:
            return nil
        }
    }
}

extension Bubble {
    var callID: Int? {
        if case .tool(let callID, _, _, _, _) = kind { return callID }
        return nil
    }
}
