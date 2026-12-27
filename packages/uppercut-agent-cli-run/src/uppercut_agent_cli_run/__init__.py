"""Run one headless turn of an agent CLI and get one result shape."""

from .environment import agent_environment
from .result import (
    Access,
    AgentRun,
    CallRefused,
    CliName,
    RunStatus,
    StreamReading,
    Usage,
    UsageCover,
)
from .run import run_agent
from .stream import read_stream

__all__ = [
    "Access",
    "AgentRun",
    "CallRefused",
    "CliName",
    "RunStatus",
    "StreamReading",
    "Usage",
    "UsageCover",
    "agent_environment",
    "read_stream",
    "run_agent",
]
__version__ = "1.0.1"
