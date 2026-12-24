import SwiftUI

protocol Page {
    func render() -> AnyView
}

struct PlayerView: View, Page {
    @Environment(\.dismiss) private var dismiss // expect: SW001
    @Environment(Player.self) private var player
    @State private var isOpen: Bool = false
    @State private var rows: [Row] = []

    var body: some View {
        VStack {
            Text("Live").onTapGesture { player.play() } // expect: SW028
            Text("Stop")
                .onTapGesture { player.stop() }
                .accessibilityAddTraits(.isButton)
            Text("Close").onTapGesture { dismiss() }
            Text("Zoom").onTapGesture(count: 2) { player.play() }
            Button("Play") { player.play() }.onTapGesture { player.play() }
            Text("New").id(UUID()) // expect: SW027
            Button("Add") { rows.append(Row(id: UUID())) }
            ForEach(rows) { Text($0.title) }
            AnyView(Text("Live")) // review: SW017
        }
        .sheet(item: $selected) { PlayerSheet(row: $0) }
    }

    func header() -> AnyView { // expect: SW017
        AnyView(Text("Live"))
    }

    func footer() -> some View {
        Text("Live")
    }

    func render() -> AnyView {
        AnyView(Text("Live"))
    }
}
