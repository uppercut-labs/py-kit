import 'package:flutter/material.dart';

class PlayerView extends StatefulWidget {
  const PlayerView({super.key});
}

class _PlayerViewState extends State<PlayerView> {
  final GlobalKey<FormState> formKey = GlobalKey<FormState>();
  late final AnimationController controller;
  late AnimationController fade;
  late AnimationController slide; // review: DF009
  int count = 0;

  @override
  void initState() {
    super.initState();
    fade = AnimationController(vsync: this);
  }

  Future<void> load() async {
    setState(() async { // expect: DF022
      count = await fetchCount();
    });
    final int next = await fetchCount();
    setState(() {
      count = next;
    });
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: <Widget>[
        Text('Live', key: UniqueKey()), // expect: DF020
        Text('Row', key: ValueKey<int>(count)),
        ListView.builder(
          itemBuilder: (context, index) => Text('Row', key: UniqueKey()), // expect: DF020
        ),
        TextButton(onPressed: () => add(UniqueKey()), child: const Text('Add')),
        GestureDetector(onTap: load, child: const Text('Play')), // expect: DF030
        GestureDetector(onTap: () => FocusScope.of(context).unfocus(), child: const Text('Page')),
        GestureDetector(onPanUpdate: drag, child: const Text('Drag')),
        Semantics(
          button: true,
          child: GestureDetector(onTap: load, child: const Text('Play')),
        ),
      ],
    );
  }
}
