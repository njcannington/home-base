import SwiftUI

/// What the right-hand side (or the pushed screen, on iPhone) shows.
enum Pane: Hashable {
    case newChat(UUID)   // a fresh id each time, so "New chat" always starts clean
    case thread(Int)
}

/// The signed-in app: conversations on the left, the open one on the right.
///
/// `NavigationSplitView` does the right thing per device: two columns on
/// iPad, a list that pushes into the chat on iPhone. The same code serves both.
struct MainView: View {
    @Environment(AppModel.self) private var app
    @State private var threads: [ThreadSummary] = []
    @State private var waitingCount = 0
    @State private var selection: Pane?
    @State private var errorText: String?

    var body: some View {
        // `@Bindable` lets us make bindings ($app.showApprovals) to an @Observable.
        @Bindable var app = app

        NavigationSplitView {
            List(selection: $selection) {
                if let errorText {
                    Text(errorText).foregroundStyle(.red)
                }
                ForEach(threads) { thread in
                    NavigationLink(value: Pane.thread(thread.id)) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(thread.title).lineLimit(1)
                            Text(thread.updated, format: .relative(presentation: .named))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .navigationTitle("Home Base")
            .refreshable { await reload() }   // pull down to refresh
            .overlay {
                if threads.isEmpty && errorText == nil {
                    ContentUnavailableView("No chats yet", systemImage: "bubble.left.and.bubble.right",
                                           description: Text("Tap the pencil to talk to SidneyBot."))
                }
            }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        selection = .newChat(UUID())
                    } label: {
                        Label("New chat", systemImage: "square.and.pencil")
                    }
                }
                if app.member?.isParent == true {
                    ToolbarItem(placement: .topBarLeading) {
                        Button {
                            app.showApprovals = true
                        } label: {
                            Label("Waiting for you", systemImage: waitingCount > 0 ? "bell.badge.fill" : "bell")
                        }
                    }
                }
                ToolbarItem(placement: .topBarLeading) {
                    Menu {
                        Text("Signed in as \(app.member?.name ?? "")")
                        Button("Sign out", role: .destructive) {
                            Task { await app.signOut() }
                        }
                    } label: {
                        Label("Account", systemImage: "person.crop.circle")
                    }
                }
            }
        } detail: {
            switch selection {
            case .newChat(let id):
                ChatView(threadID: nil, onThreadStarted: { _ in Task { await reload() } })
                    .id(id)   // a new identity resets the chat's state
            case .thread(let threadID):
                ChatView(threadID: threadID)
                    .id(threadID)
            case nil:
                ContentUnavailableView("Pick a chat", systemImage: "bubble.left",
                                       description: Text("Or start a new one with the pencil."))
            }
        }
        .task { await reload() }   // runs when the view appears
        .onChange(of: app.openThreadID) { _, threadID in
            // A notification was tapped: open its conversation.
            if let threadID {
                selection = .thread(threadID)
                app.openThreadID = nil
                Task { await reload() }
            }
        }
        .sheet(isPresented: $app.showApprovals, onDismiss: { Task { await reload() } }) {
            ApprovalsView()
        }
    }

    private func reload() async {
        guard let client = app.client else { return }
        do {
            threads = try await client.threads()
            if app.member?.isParent == true {
                waitingCount = try await client.waiting().count
            }
            errorText = nil
        } catch {
            errorText = app.handle(error)
        }
    }
}
