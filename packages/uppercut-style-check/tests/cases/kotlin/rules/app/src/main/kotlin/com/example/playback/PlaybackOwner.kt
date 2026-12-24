package com.example.playback

import java.util.* // expect: K032
import kotlinx.coroutines.GlobalScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

internal class PlaybackOwner(
    private val pending: MutableList<String>,
    val labels: MutableList<String>, // expect: K015
    val retryLimit: Int,
) {
    private val _state: MutableStateFlow<Int> = MutableStateFlow(0)
    val state: StateFlow<Int> = _state
    private val _hidden: Int = 0 // expect: K033
    val events: MutableStateFlow<Int> = MutableStateFlow(0) // expect: K015
    val names = mutableListOf<String>() // expect: K001, K015
    val snapshot: List<String> = mutableListOf("a")
    val count get() = 3 // expect: K001
    val total: Int by lazy { 3 }
    val average by lazy { 3 } // expect: K001
    private lateinit var station: String // review: K010

    override fun toString() = "owner" // expect: K001
    fun reset() { // expect: K001
        _state.value = 0
    }

    fun play(): Unit {
        val title = "Live" // expect: K001
        val (first, second) = title to title
        for (item in listOf(first, second)) {
            pending.add(item)
        }
        val double: (Int) -> Int = { value: Int -> value * 2 }
        val triple = fun(value: Int): Int { return value * 3 }
        val listener = object : Runnable { // expect: K001
            override fun run(): Unit {
                double(triple(1))
            }
        }
        val counter = object {
            val step: Int = 1
        }
        labels.map { it.trim() } // expect: K004
        labels.map { "$it" } // expect: K004
        labels.map { label -> label.trim() } // expect: K001
        labels.map { label: String -> label.trim() }
        labels.forEachIndexed { index: Int, _ -> counter.step + index }
        labels.map { it: String -> it.trim() }
        label(it = 3)
        listener.run()
    }

    fun find(name: String?): String {
        val found: String = labels.firstOrNull()!! // expect: K009
        val kept: String = requireNotNull(name) { "Every caller passes a name" }
        name?.let { value: String -> value.trim() }?.also { value: String -> labels.add(value) } // expect: K014
        name?.let { value: String -> value.trim() }?.length
        return found + kept
    }

    suspend fun refresh(): Unit {
        try {
            loadStation()
        } catch (error: Exception) { // expect: K019
            reset()
        }
        try {
            loadStation()
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            reset()
        }
        try {
            label(it = 3)
        } catch (error: Exception) {
            reset()
        }
        try {
            GlobalScope.launch { loadStation() } // expect: K018
        } catch (error: Exception) {
            reset()
        }
        runCatching { label(it = 3) }
    }

    suspend fun retry(): Unit {
        runCatching { loadStation() } // expect: K019
    }

    suspend fun retryOnce(): Unit {
        runCatching { loadStation() }.onFailure { error: Throwable ->
            if (error is CancellationException) throw error
        }
    }

    suspend fun loadStation(): Unit {
        delay(10)
    }

    fun block(): Unit {
        runBlocking { loadStation() } // review: K018
    }
}

private class Draft {
    val lines: MutableList<String> = mutableListOf()
}

internal class PlayerManager // review: K005
internal class StationSource
internal interface IPlayer // expect: K033
internal class IBeamCursor
internal class PlayerImpl : IPlayer // expect: K033
internal class HTTPSource // expect: K033
internal class IOStream
internal class station_row // expect: K033

internal const val retryDelay: Long = 3L // expect: K033
internal const val RETRY_DELAY: Long = 3L
internal val apiURL: String = "" // expect: K033
internal val apiUrl: String = ""
internal val api_url: String = "" // expect: K033

internal fun load_station(): Unit = Unit // expect: K033
internal fun parseJSON(): Unit = Unit // expect: K033
internal fun Reset(): Unit = Unit // expect: K033
internal fun StationSource(name: String): StationSource = StationSource()

public suspend fun main(): Unit {
    runBlocking { delay(10) }
}
