"""A histogram, in the form the browser reads."""

from ...domain.analysis.bands import Bands


class BandsPresenter:
    """Writes the time spent per band of one measure."""

    def __init__(self, measure_id: str) -> None:
        self._bands = Bands(measure_id)

    def present(self, counts: list[int]) -> dict[str, object]:
        """The bands with their label and share of the total, and what is needed to display them."""
        total = sum(counts) or 1
        return {
            "title": self._bands.title,
            "unit": self._bands.measure.unit,
            "type": self._bands.measure.kind,
            "bands": [
                {"label": label, "seconds": seconds, "share": seconds / total}
                for label, seconds in zip(self._bands.labels(), counts, strict=True)
            ],
        }
