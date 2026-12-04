import Foundation
import Observation
import UserNotifications

/// The app's shared state: which server, who's signed in, and where a
/// tapped notification should take you.
///
/// `@Observable` makes SwiftUI watch it: any view that reads `member`
/// redraws by itself when `member` changes. `@MainActor` means it's only
/// touched from the main thread, which is where the UI lives, so there are
/// no data races to think about.
@MainActor
@Observable
final class AppModel {
    /// Who's signed in, or nil to show the sign-in screen.
    var member: Member?
    var serverURL: URL?
    /// Set when a notification is tapped; the main screen opens it.
    var openThreadID: Int?
    var showApprovals = false

    private var token: String?
    private var pushToken: String?

    private static let serverKey = "serverURL"
    private static let memberKey = "member"

    init() {
        // Pick up where we left off: the address and who was signed in are
        // in UserDefaults, the token in the Keychain.
        let defaults = UserDefaults.standard
        serverURL = defaults.url(forKey: Self.serverKey)
        token = Keychain.read("token")
        if token != nil, let data = defaults.data(forKey: Self.memberKey) {
            member = try? JSONDecoder().decode(Member.self, from: data)
        }
    }

    /// A client for the current server and sign-in. nil before the first sign-in.
    var client: HomeBaseClient? {
        serverURL.map { HomeBaseClient(baseURL: $0, token: token) }
    }

    /// The server address built into the app (HOME_BASE_SERVER in
    /// project.yml), so nobody has to type it, least of all on a watch.
    static var builtInServer: String {
        Bundle.main.object(forInfoDictionaryKey: "HomeBaseServer") as? String ?? ""
    }

    // MARK: Signing in

    func signIn(server: String, name: String, password: String) async throws {
        guard let url = Self.normalize(server) else {
            throw APIError(message: "That doesn't look like a web address. Try the https://… .ts.net one.")
        }
        let reply = try await HomeBaseClient(baseURL: url, token: nil)
            .login(name: name.trimmingCharacters(in: .whitespaces), password: password)
        serverURL = url
        token = reply.token
        member = reply.member
        UserDefaults.standard.set(url, forKey: Self.serverKey)
        UserDefaults.standard.set(try? JSONEncoder().encode(reply.member), forKey: Self.memberKey)
        Keychain.save(reply.token, for: "token")
        await Notifications.requestPermission()
        await registerDevice()
    }

    /// Checks the saved sign-in still works (it lasts 30 days).
    func refresh() async {
        guard let client, token != nil else { return }
        do {
            member = try await client.me()
            Notifications.registerForRemote()  // the token can change; the server keeps the newest
        } catch let error as APIError where error.signedOut {
            forget()
        } catch {
            // Offline or the server's down: keep the saved sign-in and try later.
        }
    }

    func signOut() async {
        await client?.logout()
        forget()
    }

    /// Called whenever a screen sees the sign-in has expired.
    func handle(_ error: Error) -> String {
        if let error = error as? APIError, error.signedOut {
            forget()
        }
        return error.localizedDescription
    }

    private func forget() {
        token = nil
        member = nil
        Keychain.delete("token")
        UserDefaults.standard.removeObject(forKey: Self.memberKey)
    }

    // MARK: Notifications

    /// Apple hands each install a push token; the server needs it to reach us.
    func didReceivePushToken(_ data: Data) async {
        pushToken = data.map { String(format: "%02x", $0) }.joined()
        await registerDevice()
    }

    private func registerDevice() async {
        guard let client, member != nil, let pushToken else { return }
        #if DEBUG
        let sandbox = true    // run from Xcode: Apple's test push server
        #else
        let sandbox = false   // TestFlight and the App Store
        #endif
        try? await client.registerDevice(
            token: pushToken, platform: Notifications.platform,
            topic: Bundle.main.bundleIdentifier ?? "", sandbox: sandbox)
    }

    /// What a tapped notification should open.
    func open(threadID: Int?, callID: Int?) {
        if let threadID {
            openThreadID = threadID
        } else if callID != nil {
            showApprovals = true
        }
    }

    /// The Approve or Decline button on a notification. Runs without
    /// opening the app, so the result comes back as another notification.
    func decideFromNotification(callID: Int, approve: Bool) async {
        guard let client else { return }
        do {
            var reply = ""
            for try await event in client.decide(callID: callID, approve: approve) {
                if case .done(let text) = event { reply = text }
            }
            await Notifications.showLocal(title: approve ? "Approved" : "Declined", body: reply)
        } catch {
            await Notifications.showLocal(title: "That didn't go through",
                                          body: error.localizedDescription)
        }
    }

    /// "mini-pc.tail1234.ts.net" -> https://mini-pc.tail1234.ts.net
    static func normalize(_ text: String) -> URL? {
        var text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        while text.hasSuffix("/") { text.removeLast() }
        if text.isEmpty { return nil }
        if !text.contains("://") { text = "https://" + text }
        guard let url = URL(string: text), url.scheme == "https", url.host() != nil else {
            return nil
        }
        return url
    }
}
