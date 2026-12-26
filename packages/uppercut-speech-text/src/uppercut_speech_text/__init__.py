"""Text a voice says and a recogniser hears: compare the two, and derive the spoken line from the written one."""

from ._compare import Difference, differences, normalise
from ._glossary import Glossary, GlossaryError, load_glossary
from ._spoken import spoken
from .cli import main

__all__ = ["Difference", "Glossary", "GlossaryError", "differences", "load_glossary", "main", "normalise", "spoken"]
__version__ = "1.0.0"
