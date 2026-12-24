typealias StationID = String // expect: SW006
typealias Handler = (String) -> Void

enum Phase {
    case idle, playing(title: String)
    case Stopped // expect: SW032

    var label: String {
        switch self {
        case .idle: return "Idle"
        default: return "Busy" // expect: SW004
        }
    }

    var isIdle: Bool {
        switch self {
        case .idle: return true
        default: return false // review: SW004
        }
    }

    var id: String {
        switch self {
        case .idle: return "idle"
        case .playing(let title): return title
        case .Stopped: return "stopped"
        }
    }
}

enum WireField: String, CodingKey {
    case user_id
}

struct Station: Codable, Identifiable {
    let user_id: String
    var id: UUID { UUID() } // expect: SW027
    let stored: UUID = UUID()
}

struct Meters: ExpressibleByStringLiteral {
    typealias StringLiteralType = String
}

func describe(_ phase: Phase, other: Phase?, code: Int) -> String {
    switch phase {
    case .idle, .Stopped: return "Quiet"
    default: break // expect: SW004
    }
    switch code {
    case 1: return "One"
    default: break
    }
    switch (phase, code) {
    case (.idle, 1): return "Quiet"
    default: break
    }
    switch loadPhase() {
    case .idle, .Stopped: return "Quiet"
    default: break // review: SW004
    }
    switch systemState() {
    case .active, .inactive: return "Here"
    default: break
    }
    switch other {
    case nil: return "Nothing"
    case .idle: return "Quiet"
    @unknown default: return "New"
    }
}
