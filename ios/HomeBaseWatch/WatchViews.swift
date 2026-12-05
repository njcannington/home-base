import SwiftUI

/// Watch screens. They reuse the shared AppModel and ChatModel, so only
/// the drawing differs from the phone: smaller, one column, and replies by
/// dictation or Scribble (a watch TextField opens that input by itself).
struct WatchRootView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.member == nil {
            WatchSignInView()
        } else {
            WatchThreadsView()
        }
    }
}

struct WatchSignInView: View {
    @Environment(AppModel.self) private var app
    @State private var name = ""
    @State private var password = ""
    @State private var errorText: String?
    @State private var isSigningIn = false

    var body: some View {
        ScrollView {
            VStack(spacing: 8) {
                Image("Sidney")
                    .resizable()
                    .scaledToFit()
                    .frame(width: 56, height: 56)
                TextField("Name", text: $name)
                    .textContentType(.username)
                SecureField("Password", text: $password)
                if let errorText {
                    Text(errorText).font(.footnote).foregroundStyle(.red)
                }
                Button(isSigningIn ? "Signing in…" : "Sign in") {
                    Task {
                        isSigningIn = true
                        errorText = nil
                        do {
                            // The watch uses the address built into the app
                            // (HOME_BASE_SERVER in project.yml): no typing a URL on a watch.
                            try await app.signIn(server: AppModel.builtInServer, name: name,
                                                 password: password)
                        } catch {
                            errorText = error.localizedDescription
                        }
                        isSigningIn = false
                    }
                }
                .disabled(name.isEmpty || password.isEmpty || isSigningIn)
            }
        }
        .navigationTitle("Home Base")
    }
}

struct WatchThreadsView: View {
    @Environment(AppModel.self) private var app
    @State private var threads: [ThreadSummary] = []
    @State private var path: [Int] = []          // the open conversation, if any
    @State private var errorText: String?

    var body: some View {
        NavigationStack(path: $path) {
            List {
                NavigationLink(value: 0) {
                    Label("New chat", systemImage: "square.and.pencil")
                }
                if let errorText {
                    Text(errorText).font(.footnote).foregroundStyle(.red)
                }
                ForEach(threads) { thread in
                    NavigationLink(value: thread.id) {
                        Text(thread.title).lineLimit(2)
                    }
                }
                Button("Sign out", role: .destructive) {
                    Task { await app.signOut() }
                }
            }
            .navigationTitle("SidneyBot")
            // 0 means a new chat; any other number is a saved one.
            .navigationDestination(for: Int.self) { threadID in
                WatchChatView(threadID: threadID == 0 ? nil : threadID)
            }
            .task { await reload() }
            .onChange(of: app.openThreadID) { _, threadID in
                // A notification was tapped: open its conversation.
                if let threadID {
                    path = [threadID]
                    app.openThreadID = nil
                }
            }
        }
    }

    private func reload() async {
        guard let client = app.client else { return }
        do {
            threads = try await client.threads()
            errorText = nil
        } catch {
            errorText = app.handle(error)
        }
    }
}

struct WatchChatView: View {
    @Environment(AppModel.self) private var app
    @State private var chat: ChatModel
    @State private var draft = ""

    init(threadID: Int?) {
        _chat = State(initialValue: ChatModel(threadID: threadID))
    }

    var body: some View {
        ScrollViewReader { scroller in
            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(chat.bubbles) { bubble in
                        WatchBubble(bubble: bubble) { callID, approve in
                            Task { await chat.decide(callID: callID, approve: approve, using: app) }
                        }
                        .id(bubble.id)
                    }
                    if chat.isWorking {
                        ProgressView()
                    }
                    if let error = chat.errorText {
                        Text(error).font(.footnote).foregroundStyle(.red)
                    }
                    TextField("Reply", text: $draft)
                        .onSubmit {
                            let text = draft
                            draft = ""
                            Task { await chat.send(text, using: app) }
                        }
                        .disabled(chat.isWorking)
                        .id("reply")
                }
            }
            .onChange(of: chat.bubbles) { _, _ in
                withAnimation { scroller.scrollTo("reply", anchor: .bottom) }
            }
        }
        .navigationTitle(chat.threadID == nil ? "New chat" : "SidneyBot")
        .task { await chat.load(using: app) }
    }
}

struct WatchBubble: View {
    let bubble: Bubble
    let decide: (Int, Bool) -> Void

    var body: some View {
        switch bubble.kind {
        case .user(let text):
            Text(text)
                .font(.footnote)
                .padding(6)
                .frame(maxWidth: .infinity, alignment: .trailing)
                .background(Color.accentColor.opacity(0.35), in: RoundedRectangle(cornerRadius: 10))
        case .photo:
            // Photos are sent from the phone or iPad; the watch just notes one.
            Label("Photo", systemImage: "photo")
                .font(.footnote)
                .padding(6)
                .frame(maxWidth: .infinity, alignment: .trailing)
                .background(Color.accentColor.opacity(0.35), in: RoundedRectangle(cornerRadius: 10))
        case .sidney(let text):
            Text((try? AttributedString(
                markdown: text,
                options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(text))
                .font(.footnote)
                .padding(6)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(.gray.opacity(0.25), in: RoundedRectangle(cornerRadius: 10))
        case .tool(let callID, let name, _, let status, let canDecide):
            if status == "pending", canDecide, let callID {
                VStack(alignment: .leading) {
                    Text(name.toolWords).font(.footnote.bold())
                    Button("Approve") { decide(callID, true) }
                    Button("Decline", role: .destructive) { decide(callID, false) }
                }
            } else if status == "pending" {
                Text("\(name.toolWords): waiting for a parent")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            } else {
                Text("\(name.toolWords): \(status)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }
}
