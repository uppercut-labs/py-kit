package com.example.nowPlaying // expect: K031

internal class PlayerRow {
  val title: String = "A player row" // expect: K034
	val subtitle: String = "tab"
}

internal val address: String = "https://example.com/a/very/long/address/that/no/formatter/can/break/into/two/lines/index.html"
internal fun describe(firstArgument: Int, secondArgument: Int, thirdArgument: Int, fourthArgument: Int): Unit = Unit
internal val notes: String = """
	a tab inside a raw string is content
"""
