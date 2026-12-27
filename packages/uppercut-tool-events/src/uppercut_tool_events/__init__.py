"""The progress lines a command-line tool prints for the app that runs it: a reader and a writer.

The rule is in the README. The cases in the tests are what this package and the TypeScript one, @uppercut-labs/tool-events,
must both answer the same.
"""

from uppercut_tool_events.reader import (
    MAX_LINE_BYTES,
    Cancelled,
    EventReader,
    Failed,
    Fault,
    FaultCode,
    Finished,
    StreamEnd,
    StreamFormat,
    ToolEvent,
    exit_code_fits,
    read_events,
)
from uppercut_tool_events.writer import CancelReason, EventWriter

__all__ = [
    "MAX_LINE_BYTES",
    "CancelReason",
    "Cancelled",
    "EventReader",
    "EventWriter",
    "Failed",
    "Fault",
    "FaultCode",
    "Finished",
    "StreamEnd",
    "StreamFormat",
    "ToolEvent",
    "exit_code_fits",
    "read_events",
]
