"""What is on the screen, as Android's UI Automator describes it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final
from xml.etree import ElementTree

from uppercut_android_device.errors import NotOnScreen, PhoneError

BOUNDS: Final[re.Pattern[str]] = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
END: Final[str] = "</hierarchy>"
PERMISSION_PROMPTS: Final[frozenset[str]] = frozenset(
    ("com.android.permissioncontroller", "com.google.android.permissioncontroller")
)
# The buttons of "App keeps stopping" and "App isn't responding".
ERROR_DIALOG_IDS: Final[frozenset[str]] = frozenset(
    ("android:id/aerr_close", "android:id/aerr_wait", "android:id/aerr_restart")
)


@dataclass(frozen=True)
class Box:
    """A rectangle on the screen, in pixels."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def centre(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2

    @property
    def is_empty(self) -> bool:
        return self.right <= self.left or self.bottom <= self.top

    def holds(self, other: Box) -> bool:
        return (
            self.left <= other.left
            and self.top <= other.top
            and self.right >= other.right
            and self.bottom >= other.bottom
        )


@dataclass(frozen=True)
class Node:
    """One thing on the screen. `label` is its text, or else its description for screen readers."""

    text: str
    description: str
    resource_id: str
    package: str
    is_enabled: bool
    is_scrollable: bool
    box: Box

    @property
    def label(self) -> str:
        return self.text or self.description


@dataclass(frozen=True)
class Target:
    """What to look for. Every part that is given must fit.

    `text` is the whole text or description and `part` a piece of it, both in any case.
    `resource_id` is `name` or `package:id/name`.
    """

    text: str | None = None
    part: str | None = None
    resource_id: str | None = None

    def __post_init__(self) -> None:
        if not (self.text or self.part or self.resource_id):
            raise ValueError("a target needs a text, a part of one, or a resource id")

    def __str__(self) -> str:
        parts: list[str] = []
        if self.text is not None:
            parts.append(repr(self.text))
        if self.part is not None:
            parts.append(f"text with {self.part!r}")
        if self.resource_id is not None:
            parts.append(f"id {self.resource_id}")
        return " and ".join(parts)

    def fits(self, node: Node) -> bool:
        words: list[str] = [node.text.casefold(), node.description.casefold()]
        if self.text is not None and self.text.casefold() not in words:
            return False
        if self.part is not None and not any(self.part.casefold() in word for word in words):
            return False
        return self.resource_id is None or self.resource_id in (
            node.resource_id,
            node.resource_id.rpartition(":id/")[2],
        )


@dataclass(frozen=True)
class Screen:
    """Everything visible at one moment."""

    nodes: tuple[Node, ...]

    def find(self, target: Target, packages: frozenset[str]) -> tuple[Node, ...]:
        """What fits, in these apps only. A button and the text inside it count once, as the text."""
        fitting: list[Node] = [
            node for node in self.nodes if node.package in packages and target.fits(node)
        ]
        kept: list[Node] = []
        for index, node in enumerate(fitting):
            # In the list a part comes after the whole that holds it.
            if not any(node.box.holds(later.box) for later in fitting[index + 1 :]):
                kept.append(node)
        return tuple(kept)

    def one(self, target: Target, packages: frozenset[str], index: int | None) -> Node:
        """The one thing that fits, or the one at `index` when several do."""
        found: tuple[Node, ...] = self.find(target, packages)
        if not found:
            raise NotOnScreen(f"{target} is not on the screen, which shows {self.shown(packages)}")
        if index is None and len(found) > 1:
            places: str = ", ".join(f"{node.box.centre}" for node in found)
            raise NotOnScreen(f"{target} is on the screen {len(found)} times, at {places}")
        if index is not None and not 0 <= index < len(found):
            raise NotOnScreen(f"{target} is on the screen {len(found)} times, so not at {index}")
        return found[index or 0]

    def error_dialog(self) -> str | None:
        """The title of Android's own "keeps stopping" or "isn't responding" message."""
        if not any(node.resource_id in ERROR_DIALOG_IDS for node in self.nodes):
            return None
        titles: list[str] = [
            node.text for node in self.nodes if node.resource_id == "android:id/alertTitle"
        ]
        return next((title for title in titles if title), "an Android error message")

    def shown(self, packages: frozenset[str], limit: int = 12) -> str:
        """The first labels of these apps, for a message."""
        labels: list[str] = [
            repr(node.label) for node in self.nodes if node.package in packages and node.label
        ]
        more: str = f" and {len(labels) - limit} more" if len(labels) > limit else ""
        return (", ".join(labels[:limit]) + more) or "no text"

    def bounds(self) -> Box:
        """The whole screen: the first and outermost thing in the list."""
        return self.nodes[0].box


def parse_screen(text: str) -> Screen:
    """Reads what `uiautomator dump` wrote, which may have other lines around it."""
    start: int = text.find("<hierarchy")
    end: int = text.rfind(END)
    if start < 0 or end < 0:
        raise PhoneError(f"the phone did not describe its screen: {text.strip()[:200]!r}")
    try:
        root: ElementTree.Element = ElementTree.fromstring(text[start : end + len(END)])
    except ElementTree.ParseError as error:
        raise PhoneError(f"the description of the screen is damaged: {error}") from error
    nodes: list[Node] = []
    for element in root.iter("node"):
        match: re.Match[str] | None = BOUNDS.fullmatch(element.get("bounds", ""))
        if match is None:
            continue
        box: Box = Box(int(match[1]), int(match[2]), int(match[3]), int(match[4]))
        if not box.is_empty:
            nodes.append(_node(element, box))
    if not nodes:
        raise PhoneError("the phone described an empty screen")
    return Screen(tuple(nodes))


def _node(element: ElementTree.Element, box: Box) -> Node:
    return Node(
        text=element.get("text", ""),
        description=element.get("content-desc", ""),
        resource_id=element.get("resource-id", ""),
        package=element.get("package", ""),
        is_enabled=element.get("enabled") != "false",
        is_scrollable=element.get("scrollable") == "true",
        box=box,
    )
