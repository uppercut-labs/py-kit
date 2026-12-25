typedef StationId = String; // review: DF005
typedef Handler = void Function(String name);

enum Phase { idle, playing, Stopped } // expect: DF031

enum Wire implements Comparable<Wire> { first, second }

sealed class SaveResult {
  const SaveResult();
}

final class Saved extends SaveResult {
  const Saved(this.recordId);
  final String recordId;
}

final class Rejected extends SaveResult {
  const Rejected(this.reason);
  final String reason;
}

sealed class LoadFailure implements Exception {}

final class Offline extends LoadFailure {}

class station_row {} // expect: DF031

class PlayerManager {} // review: DF005

String label(SaveResult result) => switch (result) {
  Saved(recordId: final String recordId) => recordId,
  _ => 'Rejected', // expect: DF006
};

String guarded(SaveResult result, bool isQuiet) => switch (result) {
  Saved() => 'Saved',
  _ when isQuiet => '',
  _ => 'Rejected', // expect: DF006
};

String full(SaveResult result) => switch (result) {
  Saved() => 'Saved',
  Rejected() => 'Rejected',
};

bool isSaved(SaveResult result) => switch (result) {
  Saved() => true,
  _ => false, // review: DF006
};

String phaseLabel(Phase phase) {
  switch (phase) {
    case Phase.idle:
      return 'Idle';
    default: // expect: DF006
      return 'Busy';
  }
}

String pairLabel(Phase first, Phase second) => switch ((first, second)) {
  (Phase.idle, Phase.idle) => 'Idle',
  _ => 'Busy',
};

String failureLabel(Object failure) => switch (failure) {
  Offline() => 'Offline',
  _ => 'Unknown',
};

String codeLabel(int code) => switch (code) {
  1 => 'One',
  _ => 'Many',
};
