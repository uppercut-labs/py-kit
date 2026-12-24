class_name HealthPanelUI  # review: G003
extends PanelContainer


func refresh() -> void:
	queue_redraw()


func _draw() -> void:  # expect: G004
	pass
