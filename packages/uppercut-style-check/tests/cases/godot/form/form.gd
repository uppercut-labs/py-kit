extends Node

enum Phase {
	LIVE,
	DONE  # expect: G024
}

const NAMES: Array[String] = [
	"a",
	"b",
]
const PLACES: Array[String] = ["a",
	"b"]
const TABLE: Dictionary[String, int] = {
	"a": 1  # expect: G024
}
const TEXT: String = 'single'  # expect: G024
const QUOTED: String = 'say "hi"'
const RAW: String = r"a\"b && c"
const LONG_TEXT: String = """
  spaces in a text are content; and so is && here
"""


func _ready() -> void:
	if NAMES.is_empty(): return  # expect: G024
	if NAMES.is_empty() && TABLE.is_empty():  # expect: G024
		return
	if !NAMES.is_empty() || TABLE.is_empty():  # expect: G024
		return
	if NAMES != PLACES and not TABLE.is_empty():
		print(TEXT); print(QUOTED)  # expect: G024
	for name: String in NAMES: print(name)  # expect: G024
	var size: int = 1 if NAMES.is_empty() else 2
	var pick: Callable = func(names: Array[String]) -> bool: return names.is_empty()
	var first: String = NAMES[
		size - 1
	]
	var calls: Array[Callable] = [
		func() -> void:
			print(first)
	]
	# A comment may run past the limit, because it holds prose and the rule is about lines of code, not notes like this one.
	print(RAW, LONG_TEXT, pick, calls, "a text", "another text", "a third text", "a fourth text", size)  # expect: G024
	print("a single text that is too long to fit on a line of its own is not a reason to split it into smaller parts")
    print(size)  # expect: G024
