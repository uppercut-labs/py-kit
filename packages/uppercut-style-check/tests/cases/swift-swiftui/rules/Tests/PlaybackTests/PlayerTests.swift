final class PlayerTests: XCTestCase {
    var player: Player!

    func test_plays_the_first_station() -> Void {
        let title: String = player.title!
        let count = title.count // expect: SW001
    }
}
