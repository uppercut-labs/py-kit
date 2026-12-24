package com.example.playback

import androidx.compose.material3.Text as MobileText
import androidx.tv.material3.Text

@Suppress("UNUSED") // expect: K035
internal val first: Int = 1

// The platform reads this one by reflection.
@Suppress("UNUSED")
internal val second: Int = 2

@Suppress("UNUSED") // the platform reads this one by reflection
internal val third: Int = 3

@Suppress("UNUSED") internal interface Labels { // expect: K035
    fun label(): String
}
