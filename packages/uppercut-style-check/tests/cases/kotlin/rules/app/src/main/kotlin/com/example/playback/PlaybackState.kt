package com.example.playback

internal typealias StationId = String // expect: K008
internal typealias Listener = (PlaybackState) -> Unit

internal enum class Quality {
    LOW,
    HIGH_RATE,
    Medium, // expect: K033
}

internal sealed interface PlaybackState {
    data object Connecting : PlaybackState
    data class Playing(val title: String, var positionMs: Long) : PlaybackState // expect: K003
    data class Queued(val titles: MutableList<String>, val history: List<String>) : PlaybackState // expect: K003
    data class Stopped(val onStop: (MutableList<String>) -> Unit) : PlaybackState
}

internal sealed class LoadFailure(message: String) : Exception(message) {
    class Offline(message: String) : LoadFailure(message)
    class Rejected(message: String) : LoadFailure(message)
}

internal fun qualityLabel(quality: Quality): String = when (quality) {
    Quality.LOW -> "Low"
    Quality.HIGH_RATE -> "High"
    else -> "Other" // expect: K007
}

internal fun stateLabel(state: PlaybackState): String = when (state) {
    is PlaybackState.Connecting -> "Connecting"
    is PlaybackState.Playing, is PlaybackState.Queued -> "Playing"
    else -> "Stopped" // expect: K007
}

internal fun shortLabel(state: PlaybackState): String? = when (state) {
    is PlaybackState.Playing -> state.title
    is PlaybackState.Connecting -> "Connecting"
    else -> null // review: K007
}

internal fun isAudible(state: PlaybackState): Boolean = when (state) {
    is PlaybackState.Playing, is PlaybackState.Queued -> true
    else -> false
}

internal fun titleOf(state: PlaybackState): String = when (state) {
    is PlaybackState.Playing -> state.title
    else -> "Nothing"
}

// The failure may be any Throwable, so the fallback is needed.
internal fun failureLabel(failure: Throwable): String = when (failure) {
    is LoadFailure.Offline -> "Offline"
    is LoadFailure.Rejected -> "Rejected"
    else -> "Unknown"
}

internal fun openLabel(code: Int): String = when (code) {
    1 -> "One"
    2 -> "Two"
    else -> "Many"
}
