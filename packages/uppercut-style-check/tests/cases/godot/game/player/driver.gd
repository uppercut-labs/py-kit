extends CharacterBody2D

var _speed: int = 0
var speed: int = 0  # expect: G004


func _physics_process(_delta: float) -> void:
	velocity.x = _speed
