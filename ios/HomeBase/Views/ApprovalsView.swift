import SwiftUI

/// For parents: the kids' requests waiting for a yes.
struct ApprovalsView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @State private var waiting: [WaitingApproval] = []
    @State private var deciding: Int?
    @State private var errorText: String?
    @State private var loaded = false

    var body: some View {
        NavigationStack {
            List {
                if let errorText {
                    Text(errorText).foregroundStyle(.red)
                }
                ForEach(waiting) { item in
                    VStack(alignment: .leading, spacing: 6) {
                        Text("\(item.askedBy): \(item.name.toolWords)")
                            .font(.headline)
                        let details = item.input.summary
                        if !details.isEmpty {
                            Text(details).font(.subheadline).foregroundStyle(.secondary)
                        }
                        Text("In “\(item.threadTitle)”")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        HStack {
                            Button("Approve") { decide(item, approve: true) }
                                .buttonStyle(.borderedProminent)
                            Button("Decline", role: .destructive) { decide(item, approve: false) }
                                .buttonStyle(.bordered)
                        }
                        .disabled(deciding != nil)
                    }
                    .padding(.vertical, 4)
                }
            }
            .overlay {
                if loaded && waiting.isEmpty && errorText == nil {
                    ContentUnavailableView("Nothing waiting", systemImage: "checkmark.circle",
                                           description: Text("The kids' requests show up here."))
                }
            }
            .navigationTitle("Waiting for you")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .refreshable { await load() }
            .task { await load() }
        }
    }

    private func load() async {
        guard let client = app.client else { return }
        do {
            waiting = try await client.waiting()
            errorText = nil
        } catch {
            errorText = app.handle(error)
        }
        loaded = true
    }

    private func decide(_ item: WaitingApproval, approve: Bool) {
        guard let client = app.client else { return }
        Task {
            deciding = item.callId
            do {
                // Read the whole reply so the turn finishes; the kid gets
                // a notification with SidneyBot's answer.
                for try await _ in client.decide(callID: item.callId, approve: approve) {}
            } catch {
                errorText = app.handle(error)
            }
            deciding = nil
            await load()
        }
    }
}
