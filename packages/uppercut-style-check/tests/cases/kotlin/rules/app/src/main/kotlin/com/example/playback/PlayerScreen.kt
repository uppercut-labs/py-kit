package com.example.playback

import androidx.compose.material3.Text // expect: K026
import androidx.tv.material3.Button

@Composable
internal fun PlayerScreen(model: PlayerViewModel, modifier: Modifier = Modifier): Unit {
    val state: Int by model.state.collectAsState() // expect: K024
    val title: String by model.title.collectAsStateWithLifecycle()
    var isOpen by remember { mutableStateOf(false) } // expect: K001
    PlayerTitle(title)
}

@Composable
internal fun playerRow(title: String): Unit { // expect: K023
    Text(title)
}

@Composable
internal fun rememberLabel(): String = remember { "Live" }

@Composable
internal fun PlayerBadge(model: PlayerViewModel): Unit { // review: K023
    Text(model.name)
}

@Stable
internal class BadgeState(var size: Int, val shape: Int) { // expect: K025
    var isOpen: Boolean by mutableStateOf(false)
    var color: Int = 0 // expect: K025
    private var cache: Int = 0
    var width: Int
        get() = cache
        set(value) {
            cache = value
        }
}

@Immutable
internal class BadgeColors(val all: MutableList<Int>, val first: Int) // expect: K015, K025

@Immutable
internal class BadgeSizes {
    val all = mutableListOf<Int>() // expect: K001, K015, K025
    val fixed: List<Int> = listOf(1)
}
