package com.example

internal class PlaybackTest {
    private lateinit var owner: PlaybackOwner
    val seen: MutableList<String> = mutableListOf()

    fun `plays the first station`(): Unit {
        val label: String = seen.map { it.trim() }.firstOrNull()!!
        runBlocking { owner.play() }
        val title = label // expect: K001
    }

    fun plays_the_first_station(): Unit = Unit
}
