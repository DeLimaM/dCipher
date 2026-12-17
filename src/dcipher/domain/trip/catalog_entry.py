"""A signal of a trip, as the dashboard names it."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CatalogEntry:
    """Label and unit of the current definitions, source of the recording, and status: `unverified`, `unseen`, none."""

    name: str
    label: str
    unit: str
    source: str
    status: str

    def to_json(self) -> dict[str, object]:
        """The form the browser reads."""
        return dict(vars(self))
