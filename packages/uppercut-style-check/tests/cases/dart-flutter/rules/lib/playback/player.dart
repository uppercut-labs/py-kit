import 'dart:async';
import 'dart:convert';

var count = 0; // expect: DF001
final List<String> names = <String>[];
const int maxRetries = 3;
const int MAX_RETRIES = 3; // expect: DF031

class Player {
  Player(this.title, {required this.limit});
  Player.empty() : this('', limit: 0);

  factory Player.fromJson(Map<String, dynamic> json) => Player(json['title'] as String, limit: 0);

  final String title;
  final limit; // expect: DF001
  final int retry_count = 0;
  late int position; // review: DF009
  late final int total = names.length;

  get length => title.length; // expect: DF001
  int get size => title.length;
  set level(value) {} // expect: DF001

  reset() {} // expect: DF001
  void load_station() {} // expect: DF031
  void play(volume, {int? start}) {} // expect: DF001
  dynamic raw() => null; // expect: DF010

  @override
  dynamic noSuchMethod(Invocation invocation) => null;

  @override
  bool operator ==(Object other) => other is Player;

  Future<void> refresh() async {
    final title = this.title; // expect: DF001
    final (String first, String second) = (title, title);
    for (final item in names) {
      names.add(item + first + second);
    }
    names.map((name) => name.trim()); // expect: DF015
    names.map((String name) => name.trim());
    names.map((_) => 1);
    final String? found = names.firstOrNull;
    final int size = found!.length; // expect: DF008
    if (!found.isEmpty && found != title) assert(size > 0);
    assert(names.remove(title)); // review: DF012
  }

  void start() async {} // expect: DF024

  @override
  void open() async {}

  Future stop() async {} // expect: DF024
  Future<void> close() async {}

  bool isPending(Object value) => value is Future;

  Future<void> save() async {
    try {
      await close();
    } catch (error) { // expect: DF011
      print(error);
    }
    try {
      await close();
    } catch (error, trace) {
      handleFailure(error, trace);
    }
    try {
      await close();
    } on FormatException catch (error) {
      print(error);
    }
    try {
      await close();
    } catch (error) {
      rethrow;
    }
  }

  void detach() {
    unawaited(close()); // expect: DF025
    unawaited(save());
    unawaited(close().catchError((Object error) {}));
    unawaited(names.first.upload()); // review: DF025
    close().ignore(); // expect: DF025
  }

  void readJson(String text) {
    assert(text.isNotEmpty); // review: DF012
    final Object? value = jsonDecode(text);
    final Map<String, dynamic> fields = jsonDecode(text) as Map<String, dynamic>;
    final List<String> titles = jsonDecode(text) as List<String>; // expect: DF010
    final int code = jsonDecode(text); // expect: DF010
    final Object? first = jsonDecode(text)['first']; // expect: DF010
    print([value, fields, titles, code, first]);
  }
}

class Station {
  final int retry_count = 0; // expect: DF031
}
