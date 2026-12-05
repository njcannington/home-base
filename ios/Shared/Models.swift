import Foundation

// The shapes the Home Base server sends back, as Swift types.
//
// `Codable` (here just `Decodable`) lets JSONDecoder build these straight
// from the server's JSON. The decoder in HomeBaseClient uses
// `.convertFromSnakeCase`, so the server's `call_id` arrives as `callId`
// and `updated_at` as `updatedAt` without writing any mapping by hand.

/// Someone in the family who can sign in.
struct Member: Codable, Equatable {
    let id: Int
    let name: String
    let role: String   // "parent" or "kid"

    // A computed property: worked out each time it's read, never stored.
    var isParent: Bool { role == "parent" }
}

/// What POST /api/login answers when the app signs in.
struct LoginResponse: Decodable {
    let id: Int
    let name: String
    let role: String
    let token: String

    var member: Member { Member(id: id, name: name, role: role) }
}

/// One saved conversation in the list.
/// `Identifiable` (it has an `id`) is what lets SwiftUI's List and ForEach
/// tell rows apart; `Hashable` lets it be a navigation value.
struct ThreadSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let title: String
    let updatedAt: Double   // seconds since 1970, as Python's time.time()

    var updated: Date { Date(timeIntervalSince1970: updatedAt) }
}

/// A saved conversation, as GET /api/threads/{id} returns it.
struct ThreadDetail: Decodable {
    let id: Int
    let title: String
    let items: [ThreadItem]
}

/// One line of a saved conversation: a text bubble (role "user" or
/// "assistant"), a photo someone sent (`imageId`), or a tool SidneyBot used
/// (role "tool"). Optionals (`?`) are the fields only some items have.
struct ThreadItem: Decodable {
    let role: String
    let text: String?
    let imageId: Int?
    let callId: Int?
    let name: String?
    let input: JSONValue?
    let status: String?
    let canDecide: Bool?
}

/// A kid's request waiting for a parent (GET /api/approvals).
struct WaitingApproval: Decodable, Identifiable {
    let callId: Int
    let name: String
    let input: JSONValue
    let askedBy: String
    let threadTitle: String

    var id: Int { callId }
}

/// Any JSON value. A tool's input can be any shape, so it's decoded into
/// this instead of a fixed struct. An `enum` with associated values is
/// Swift's way to say "exactly one of these, carrying its own data".
enum JSONValue: Decodable, Hashable {
    case string(String)
    case number(Double)
    case bool(Bool)
    case array([JSONValue])
    case object([String: JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        // Try each kind in turn; `try?` turns a failed attempt into nil.
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Double.self) {
            self = .number(value)
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else if let value = try? container.decode([JSONValue].self) {
            self = .array(value)
        } else {
            self = .object(try container.decode([String: JSONValue].self))
        }
    }

    /// A short readable version, for showing what a tool was asked to do.
    var summary: String {
        switch self {
        case .string(let s): return s
        case .number(let n): return n == n.rounded() ? String(Int(n)) : String(n)
        case .bool(let b): return b ? "yes" : "no"
        case .null: return ""
        case .array(let items): return items.map(\.summary).joined(separator: ", ")
        case .object(let fields):
            return fields.keys.sorted()
                .map { key in "\(key): \(fields[key]!.summary)" }
                .joined(separator: ", ")
        }
    }
}

/// One event from a streamed reply (POST /api/chat and /api/approvals/{id}).
/// The server sends `{"type": "text", "text": "..."}` and friends; this
/// turns each into a case you can `switch` over.
enum ChatEvent: Decodable {
    case thread(id: Int)                       // a new conversation was started
    case text(String)                          // a piece of SidneyBot's reply
    case tool(callId: Int, name: String, status: String)
    case approval(callId: Int, name: String, input: JSONValue, canDecide: Bool)
    case waiting                               // paused until someone approves
    case retry                                 // drop the text so far: a bigger model is redoing it
    case done(String)                          // the whole reply
    case error(String)
    case unknown                               // a newer server's event this app doesn't know

    private enum CodingKeys: String, CodingKey {
        case type, id, text, callId, name, status, input, canDecide, message
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        switch try c.decode(String.self, forKey: .type) {
        case "thread":
            self = .thread(id: try c.decode(Int.self, forKey: .id))
        case "text":
            self = .text(try c.decode(String.self, forKey: .text))
        case "tool":
            self = .tool(callId: try c.decode(Int.self, forKey: .callId),
                         name: try c.decode(String.self, forKey: .name),
                         status: try c.decode(String.self, forKey: .status))
        case "approval":
            self = .approval(callId: try c.decode(Int.self, forKey: .callId),
                             name: try c.decode(String.self, forKey: .name),
                             input: try c.decodeIfPresent(JSONValue.self, forKey: .input) ?? .null,
                             canDecide: try c.decodeIfPresent(Bool.self, forKey: .canDecide) ?? false)
        case "waiting":
            self = .waiting
        case "retry":
            self = .retry
        case "done":
            self = .done(try c.decodeIfPresent(String.self, forKey: .text) ?? "")
        case "error":
            self = .error(try c.decodeIfPresent(String.self, forKey: .message) ?? "Something went wrong.")
        default:
            self = .unknown
        }
    }
}

extension String {
    /// "clear_groceries" -> "Clear groceries", for showing tool names.
    var toolWords: String {
        let words = replacingOccurrences(of: "_", with: " ")
        return words.prefix(1).uppercased() + words.dropFirst()
    }
}
