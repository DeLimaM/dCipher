"""A value computed from others."""

from dataclasses import dataclass

from .formula import Formula


@dataclass(frozen=True)
class Derived:
    """Signal computed from other signals."""

    name: str
    label: str
    unit: str
    formula: Formula
    status: str = ""
    trigger: frozenset[str] = frozenset()  # signals whose arrival recomputes it; empty: any of its inputs

    @property
    def triggers(self) -> frozenset[str]:
        """The signals whose new value recomputes this one."""
        return self.trigger or self.formula.names
