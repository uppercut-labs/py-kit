void main() {
  late Player player;
  final String title = player.title!;
  final size = title.length; // expect: DF001
  try {
    player.play();
  } catch (error) {
    print(error);
  }
}
