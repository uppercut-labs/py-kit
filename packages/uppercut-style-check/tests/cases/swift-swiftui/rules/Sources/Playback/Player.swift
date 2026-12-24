import Foundation

protocol Playing {
    func play() // expect: SW001
    func stop() -> Void
    var limit: Int { get }
}

protocol IPlayer {} // expect: SW032
struct IBeam {}
final class PlayerImpl {} // expect: SW032
final class SessionManager {} // review: SW032
struct station_row {} // expect: SW032
final class iPadPlayer {}

final class Player: Playing {
    static let shared: Player = Player() // review: SW015
    let limit = 3 // expect: SW001
    let maxLimit: Int = 3
    static let MAX_RETRIES: Int = 3 // expect: SW032
    var retry_count: Int = 0 // expect: SW032
    var window: Window! // expect: SW005
    @IBOutlet weak var title: Label!
    nonisolated(unsafe) var cache: Int = 0 // expect: SW021
    // Only the audio thread touches this after start.
    nonisolated(unsafe) var level: Int = 0
    fileprivate var hidden: Int = 0 // review: SW031

    init(limit: Int) {}
    required init?(coder: NSCoder) { fatalError("Not loaded from a nib") }
    deinit {}

    func play() -> Void {
        let title = "Live" // expect: SW001
        let (first, second) = (title, title)
        for item in [first, second] { print(item) }
        if let first = window { print(first) }
        guard let window = window else { return }
        let double = { (value: Int) -> Int in value * 2 }
        let triple = { value in value * 3 } // expect: SW001
        let names: [String] = [first].map { $0.trimmed() } // expect: SW001
        let labels: [String] = [first].map { (name: String) -> String in name.trimmed() }
        window.show(names + labels, double(1), triple(1))
    }

    func stop() { // expect: SW001
        cache = 0
    }

    func load_station() -> Void {} // expect: SW032
    @objc func handle_tap() -> Void {}
    override func attach(_ view: View!) -> Void {}

    func read(_ value: Any?, at path: String) throws -> String {
        let text: String = value as! String // expect: SW007
        let element: AXUIElement = value as! AXUIElement
        let other: String? = value as? String
        let data: Data = try! Data(contentsOf: path) // expect: SW007
        let kept: Data = try Data(contentsOf: path)
        try? save(kept) // review: SW008
        try? FileManager.default.removeItem(at: path)
        let saved: Bool? = try? save(data)
        let isReady: Bool = !other.isEmpty && text != other
        if saved == nil, !isReady { fatalError("No station") } // review: SW009
        return other! // expect: SW005
    }

    func start() -> Void {
        Task.detached { self.play() } // review: SW019
        Task { self.play() }
    }
}

final class Buffer: @unchecked Sendable {} // expect: SW022

/// The lock guards every field.
final class Ring: @unchecked Sendable {}
