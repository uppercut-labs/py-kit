"""The environment an agent starts with."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Final

from .result import CliName

BILLING_VARIABLES: Final[Mapping[CliName, frozenset[str]]] = {
    "claude": frozenset(
        {
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_BASE_URL",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_USE_FOUNDRY",
        }
    ),
    "codex": frozenset(
        {
            "OPENAI_API_KEY",
            "CODEX_API_KEY",
            "OPENAI_BASE_URL",
            "OPENAI_API_BASE",
            "AZURE_OPENAI_API_KEY",
            "OPENAI_ORG_ID",
            "OPENAI_PROJECT_ID",
        }
    ),
    "grok": frozenset({"XAI_API_KEY", "GROK_CODE_XAI_API_KEY", "CURSOR_API_KEY"}),
    "agy": frozenset({"GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI"}),
}
"""Variables that move a run from the signed-in account to a key, a cloud account or another endpoint."""

# A Claude Code session hands its own switches to everything it starts. A nested run keeps only these.
NESTED_CLAUDE_KEEP: Final[frozenset[str]] = frozenset(
    {"CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH", "CLAUDE_CONFIG_DIR"}
)

QUIET_DEFAULTS: Final[Mapping[CliName, Mapping[str, str]]] = {
    "claude": {"NO_COLOR": "1", "DISABLE_AUTOUPDATER": "1"},
    "codex": {"NO_COLOR": "1"},
    "grok": {"NO_COLOR": "1"},
    "agy": {"NO_COLOR": "1", "AGY_CLI_DISABLE_AUTO_UPDATE": "1"},
}


def agent_environment(
    cli: CliName, base: Mapping[str, str] | None = None, *, keep_api_keys: bool = False
) -> dict[str, str]:
    """A copy of `base` (default: this process's environment) that is safe to start `cli` with.

    An API key in the environment outranks the signed-in account in every one of these CLIs, so a subscription run
    would quietly become a billed one. The CLI's own keys and endpoints are removed unless `keep_api_keys` is set.
    Inside a Claude Code session, that session's own variables are removed too.
    """
    source: Mapping[str, str] = os.environ if base is None else base
    nested: bool = bool(source.get("CLAUDECODE"))
    kept: dict[str, str] = {}
    for name, value in source.items():
        upper: str = name.upper()
        if not keep_api_keys and upper in BILLING_VARIABLES[cli]:
            continue
        is_session_variable: bool = upper == "CLAUDECODE" or upper.startswith("CLAUDE_")
        is_kept_key: bool = keep_api_keys and upper in BILLING_VARIABLES["claude"]
        if nested and is_session_variable and upper not in NESTED_CLAUDE_KEEP and not is_kept_key:
            continue
        kept[name] = value
    for name, value in QUIET_DEFAULTS[cli].items():
        kept.setdefault(name, value)
    return kept
