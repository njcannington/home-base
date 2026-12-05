import Foundation

/// An error the server explained (it sends `{"error": "..."}`), or one of
/// our own. `LocalizedError` makes `error.localizedDescription` show the
/// message, so views can print it as is.
struct APIError: LocalizedError {
    let message: String
    var signedOut = false   // the sign-in is gone: show the sign-in screen

    var errorDescription: String? { message }
}

/// Talks to the Home Base server. Every screen goes through this.
///
/// It's a `struct` holding only constants, so it's cheap to make and safe
/// to pass between tasks (`Sendable`). AppModel makes a fresh one whenever
/// the server address or sign-in changes.
///
/// Calls are `async`: they wait for the network without freezing the
/// screen. You call them with `try await client.threads()`.
struct HomeBaseClient: Sendable {
    let baseURL: URL
    let token: String?

    private static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    // MARK: Signing in and out

    func login(name: String, password: String) async throws -> LoginResponse {
        // "client": "app" asks for the session token back instead of a cookie.
        try await send("POST", "/api/login",
                       body: ["name": name, "password": password, "client": "app"])
    }

    func me() async throws -> Member {
        try await send("GET", "/api/me")
    }

    /// Ends this sign-in on the server. The server then stops sending
    /// notifications to this device too.
    func logout() async {
        let _: [String: Bool]? = try? await send("POST", "/api/logout", body: [String: String]())
    }

    // MARK: Conversations

    func threads() async throws -> [ThreadSummary] {
        try await send("GET", "/api/threads")
    }

    func thread(_ id: Int) async throws -> ThreadDetail {
        try await send("GET", "/api/threads/\(id)")
    }

    /// Kids' requests waiting for a parent. Always empty for kids.
    func waiting() async throws -> [WaitingApproval] {
        try await send("GET", "/api/approvals")
    }

    /// Send a message and get SidneyBot's reply as it's written.
    /// Pass threadID nil to start a new conversation. `photos` are JPEG
    /// data; they go as base64 text inside the JSON.
    func chat(threadID: Int?, text: String, photos: [Data] = [])
        -> AsyncThrowingStream<ChatEvent, Error>
    {
        var body: [String: AnyEncodable] = ["text": AnyEncodable(text)]
        if let threadID { body["thread_id"] = AnyEncodable(threadID) }
        if !photos.isEmpty {
            let images = photos.map {
                ["media_type": "image/jpeg", "data": $0.base64EncodedString()]
            }
            body["images"] = AnyEncodable(images)
        }
        return stream("/api/chat", body: body)
    }

    /// A photo from one of your conversations, as the bytes of the image file.
    func image(_ id: Int) async throws -> Data {
        let (data, response) = try await URLSession.shared.data(
            for: request("GET", "/api/images/\(id)"))
        try Self.check(response, data: data)
        return data
    }

    /// Approve or decline a waiting request, then hear the rest of the reply.
    func decide(callID: Int, approve: Bool) -> AsyncThrowingStream<ChatEvent, Error> {
        stream("/api/approvals/\(callID)", body: ["approve": approve])
    }

    // MARK: Notifications

    /// Tell the server where to send this device's notifications.
    /// `sandbox` is true for builds run from Xcode, which use Apple's test
    /// push server; TestFlight and App Store builds use the real one.
    func registerDevice(token pushToken: String, platform: String, topic: String,
                        sandbox: Bool) async throws {
        let body: [String: AnyEncodable] = [
            "token": AnyEncodable(pushToken), "platform": AnyEncodable(platform),
            "topic": AnyEncodable(topic), "sandbox": AnyEncodable(sandbox),
        ]
        let _: [String: Bool] = try await send("POST", "/api/devices", body: body)
    }

    // MARK: Plumbing

    private func request(_ method: String, _ path: String) -> URLRequest {
        var request = URLRequest(url: baseURL.appending(path: path))
        request.httpMethod = method
        request.timeoutInterval = 120   // a long turn can take a while
        if let token {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    /// One request, one JSON answer. The return type picks what it's
    /// decoded into: `let list: [ThreadSummary] = try await send(...)`.
    /// Generics (`<Answer: Decodable>`) let one function serve every call.
    private func send<Answer: Decodable>(_ method: String, _ path: String) async throws -> Answer {
        try await finish(request(method, path))
    }

    private func send<Answer: Decodable, Body: Encodable>(
        _ method: String, _ path: String, body: Body
    ) async throws -> Answer {
        var request = request(method, path)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(body)
        return try await finish(request)
    }

    private func finish<Answer: Decodable>(_ request: URLRequest) async throws -> Answer {
        let (data, response) = try await URLSession.shared.data(for: request)
        try Self.check(response, data: data)
        return try Self.decoder.decode(Answer.self, from: data)
    }

    /// Streamed replies come as server-sent events: lines that start with
    /// `data: ` followed by one JSON event. `URLSession.bytes` hands us the
    /// response a line at a time while it's still arriving, so SidneyBot's
    /// reply can appear word by word.
    private func stream<Body: Encodable>(_ path: String, body: Body)
        -> AsyncThrowingStream<ChatEvent, Error>
    {
        var request = request("POST", path)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONEncoder().encode(body)

        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, response) = try await URLSession.shared.bytes(for: request)
                    if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                        // Not a stream: a plain JSON error. Read it all, then report it.
                        var data = Data()
                        for try await byte in bytes { data.append(byte) }
                        try Self.check(response, data: data)
                    }
                    for try await line in bytes.lines where line.hasPrefix("data: ") {
                        let json = Data(line.dropFirst("data: ".count).utf8)
                        continuation.yield(try Self.decoder.decode(ChatEvent.self, from: json))
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            // If the screen goes away mid-reply, stop reading.
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    /// Throws an APIError for any answer that isn't a success.
    private static func check(_ response: URLResponse, data: Data) throws {
        guard let http = response as? HTTPURLResponse else { return }
        guard !(200..<300).contains(http.statusCode) else { return }
        struct ErrorBody: Decodable { let error: String }
        let message = (try? decoder.decode(ErrorBody.self, from: data))?.error
            ?? "The server answered \(http.statusCode)."
        throw APIError(message: message, signedOut: http.statusCode == 401)
    }
}

/// Lets one dictionary hold a mix of strings, numbers and true/false for
/// a JSON body. ("Type erasure": it hides each value's own type behind one.)
struct AnyEncodable: Encodable {
    private let encodeValue: (Encoder) throws -> Void

    init<Value: Encodable>(_ value: Value) {
        encodeValue = { encoder in try value.encode(to: encoder) }
    }

    func encode(to encoder: Encoder) throws {
        try encodeValue(encoder)
    }
}
