"""Named errors for the benchmark's protocol guards (RM-L1).

Each subclasses AssertionError so callers and tests written against the bare
`assert` it replaced still catch it, but unlike `assert` it still fires under
`python -O`. Kept in a module of its own so evaluate.py and costmodel.py can
both raise them without importing each other.
"""

from __future__ import annotations


class DesignSplitViolation(AssertionError):
    """A selection step that may only see design (or validation) rows got others."""


class InvariantViolation(AssertionError):
    """An internal consistency check failed (signal set, confusion totals...)."""
