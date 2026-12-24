class_name Sword  # expect: G003
extends RefCounted

enum Kind { BLADE }


func _swing() -> void:
	print("swing")


func swing() -> void:  # expect: G004
	_swing()


func _draw(card: int) -> void:
	print(card)
