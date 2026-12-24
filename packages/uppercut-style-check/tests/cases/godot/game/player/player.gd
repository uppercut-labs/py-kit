@tool
class_name Player
extends CharacterBody2D
## Owns the player's movement.

signal health_changed(amount: int)
signal looted(item)  # expect: G001
signal Died  # expect: G003

enum Stance { STANDING, CROUCHING }
enum Moods { HAPPY }  # expect: G003
enum Status { READY, notReady }  # expect: G003

const Kind = Weapon.Kind
const WeaponScript = preload("res://player/weapon.gd")  # expect: G019
const DRIVER: GDScript = preload("res://player/driver.gd")
const Coin: PackedScene = preload("res://player/coin.tscn")  # expect: G003
const MAX_SPEED: float = 240.0
const MIN_SPEED = 10.0  # expect: G001
const GROUP_ENEMIES: StringName = &"enemies"

static var count: int = 0

@export_group("Movement")
@export var speed: float = 240.0
@export_range(1, 20, 1)
var max_health: int = 5

var stance := Stance.STANDING  # expect: G001
var weapon = null  # expect: G001
var moveSpeed: float = 1.0  # expect: G003
var health: int = 5:
	set(value):
		health = value
		health_changed.emit(value)
var _position: Vector2 = Vector2.ZERO
var _clock: float = 0.0
var _steps: int = 0

@onready var _bar: ProgressBar = %HealthBar


static func create() -> Player:
	var player: Player = Player.new()
	player.weapon = WeaponScript.new()
	player.set_script(DRIVER)
	return player


func _init() -> void:
	var bar: Node = $HealthBar  # expect: G015
	var unique: Node = %HealthBar  # expect: G015
	var half: int = 5 %2
	print(bar, unique, half)
	ready.connect(func() -> void: print($HealthBar))


func _ready() -> void:
	_bar = $HealthBar
	health_changed.connect(_on_health_changed)
	connect("health_changed", _on_health_changed)  # expect: G007
	emit_signal("health_changed", 3)  # expect: G007
	health_changed.emit(3)
	add_to_group("enemies")  # expect: G014
	add_to_group(GROUP_ENEMIES)
	var target: Node = get_tree().get_first_node_in_group(GROUP_ENEMIES)  # expect: G014
	print(target, get_parent().get_parent())  # expect: G005
	print($"../../Door", get_node("../Door"), "../../a.txt")  # expect: G005


func _process(delta: float) -> void:
	_clock += delta
	await get_tree().process_frame  # expect: G018
	if Input.is_key_pressed(KEY_SPACE):  # review: G017
		_steps += 1


func _physics_process(delta: float) -> void:  # review: G016
	_clock -= delta
	var steps: int = 1
	_position.x += float(steps)
	if Input.is_action_pressed(&"jump"):
		jump()


func jump() -> void:
	for index in 3:  # expect: G001
		print(index)
	for index: int in 3:
		print(index)
	match stance:
		var other when other == Stance.STANDING:
			print(other)
		var rest:
			print(rest)
	var names: Dictionary[String, int] = {"a": 1}
	assert(names.erase("a"))  # expect: G021
	assert(names.has("a"))
	var temporary: Object = Object.new()
	temporary.free()  # review: G020
	queue_free()


func untyped(first, second: int, third := 3):  # expect: G001
	var call_it: Callable = func(x): return x  # expect: G001
	var typed: Callable = func(x: int) -> int: return x
	print(first, second, third, call_it, typed)


func badName() -> void:  # expect: G003
	@warning_ignore("integer_division")  # expect: G002
	print(5 / 2)
	@warning_ignore("integer_division")  # Whole hearts only.
	print(5 / 2)
	# Whole hearts only.
	@warning_ignore("integer_division")
	print(5 / 2)


func _on_health_changed(amount: int) -> void:
	print(amount, Kind)


class Cache:
	var size: int = 0
