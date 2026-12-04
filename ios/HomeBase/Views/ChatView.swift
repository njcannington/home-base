import SwiftUI

/// One conversation with Sidney: the bubbles, approvals, and a box to type in.
struct ChatView: View {
    @Environment(AppModel.self) private var app
    @State private var chat: ChatModel
    @State private var draft = ""
    @FocusState private var typing: Bool

    init(threadID: Int?, onThreadStarted: ((Int) -> Void)? = nil) {
        let model = ChatModel(threadID: threadID)
        model.onThreadStarted = onThreadStarted
        // `_chat` is the @State's storage; this sets its first value.
        _chat = State(initialValue: model)
    }

    var body: some View {
        ScrollViewReader { scroller in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    ForEach(chat.bubbles) { bubble in
                        BubbleView(bubble: bubble, isWorking: chat.isWorking) { callID, approve in
                            Task { await chat.decide(callID: callID, approve: approve, using: app) }
                        }
                        .id(bubble.id)
                    }
                    if chat.isWorking {
                        HStack(spacing: 8) {
                            SidneyAvatar(size: 28)
                            ProgressView()
                        }
                        .id("working")
                    }
                    if let error = chat.errorText {
                        Text(error)
                            .font(.footnote)
                            .foregroundStyle(.red)
                    }
                }
                .padding()
            }
            .defaultScrollAnchor(.bottom)
            // Keep the newest message in view as the reply streams in.
            .onChange(of: chat.bubbles) { _, bubbles in
                if let last = bubbles.last {
                    withAnimation { scroller.scrollTo(last.id, anchor: .bottom) }
                }
            }
        }
        .safeAreaInset(edge: .bottom) { inputBar }
        .navigationTitle(chat.title)
        .navigationBarTitleDisplayMode(.inline)
        .task { await chat.load(using: app) }
        .onAppear { if chat.threadID == nil { typing = true } }
    }

    private var inputBar: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("Message Sidney", text: $draft, axis: .vertical)
                .lineLimit(1...5)
                .focused($typing)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: 18))
            Button {
                let text = draft
                draft = ""
                Task { await chat.send(text, using: app) }
            } label: {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.system(size: 30))
            }
            .disabled(draft.trimmingCharacters(in: .whitespaces).isEmpty || chat.isWorking)
            .accessibilityLabel("Send")
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(.bar)
    }
}

/// Sidney's face, from the asset catalog.
struct SidneyAvatar: View {
    var size: CGFloat = 32

    var body: some View {
        Image("Sidney")
            .resizable()
            .scaledToFit()
            .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

/// One bubble. Approve and Decline only show while a request is waiting
/// and this person may decide it.
struct BubbleView: View {
    let bubble: Bubble
    let isWorking: Bool
    let decide: (Int, Bool) -> Void

    var body: some View {
        switch bubble.kind {
        case .user(let text):
            HStack {
                Spacer(minLength: 48)
                Text(text)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .foregroundStyle(.white)
                    .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 18))
                    .textSelection(.enabled)
            }
        case .sidney(let text):
            HStack(alignment: .top, spacing: 8) {
                SidneyAvatar()
                Text(markdown(text))
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(.fill.secondary, in: RoundedRectangle(cornerRadius: 18))
                    .textSelection(.enabled)
                Spacer(minLength: 32)
            }
        case .tool(let callID, let name, let input, let status, let canDecide):
            toolRow(callID: callID, name: name, input: input, status: status, canDecide: canDecide)
        }
    }

    @ViewBuilder
    private func toolRow(callID: Int?, name: String, input: String, status: String,
                         canDecide: Bool) -> some View {
        if status == "pending" {
            VStack(alignment: .leading, spacing: 8) {
                Label(name.toolWords, systemImage: "hand.raised")
                    .font(.headline)
                if !input.isEmpty {
                    Text(input).font(.subheadline).foregroundStyle(.secondary)
                }
                if canDecide, let callID {
                    HStack {
                        Button("Approve") { decide(callID, true) }
                            .buttonStyle(.borderedProminent)
                        Button("Decline", role: .destructive) { decide(callID, false) }
                            .buttonStyle(.bordered)
                    }
                    .disabled(isWorking)
                } else {
                    Text("Waiting for a parent to say yes.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .padding()
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.yellow.opacity(0.15), in: RoundedRectangle(cornerRadius: 14))
        } else {
            Label("\(name.toolWords): \(Self.statusWords[status] ?? status)",
                  systemImage: status == "declined" || status == "error"
                      ? "xmark.circle" : "checkmark.circle")
                .font(.caption)
                .foregroundStyle(.secondary)
                .padding(.leading, 40)
        }
    }

    private static let statusWords = [
        "done": "done", "approved": "approved", "declined": "declined", "error": "didn't work",
    ]

    /// Sidney writes in Markdown. This shows **bold**, *italics* and links,
    /// and keeps line breaks; anything it can't read shows as plain text.
    private func markdown(_ text: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(
            interpretedSyntax: .inlineOnlyPreservingWhitespace)
        return (try? AttributedString(markdown: text, options: options)) ?? AttributedString(text)
    }
}
