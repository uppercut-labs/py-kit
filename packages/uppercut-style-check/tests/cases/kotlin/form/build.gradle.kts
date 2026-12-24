import org.gradle.api.*  // expect: K032

val versionName by extra("1.0.0")
val folders: List<String> = listOf("a").filter { it.isNotEmpty() }
val target = "release" // expect: K001
