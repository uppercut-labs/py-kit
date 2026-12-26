"""Replace exact text in files, all or nothing."""

from ._replace import Edit, ReplaceError, apply_edits, plan_edits, replace_in
from ._script import parse_script

__all__ = ["Edit", "ReplaceError", "apply_edits", "parse_script", "plan_edits", "replace_in"]
__version__ = "1.0.0"
