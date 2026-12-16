"""Numbers of the board's decoding table."""

import math

from .live_table_error import LiveTableError

MAX_EXACT_INT = 2**53  # integers the board keeps exact in a double


class TableNumber:
    """Writes the numbers of the table so that the board reads back exactly the same ones."""

    @staticmethod
    def text(value: object) -> str:
        """A constant as Python wrote it: an int without a dot, a float by its repr (read back exactly by strtod)."""
        if isinstance(value, int) and not isinstance(value, bool):
            if abs(value) >= MAX_EXACT_INT:
                raise LiveTableError(f"constant {value} (not exact in a double)")
            return str(value)
        if not isinstance(value, float) or not math.isfinite(value):
            raise LiveTableError(f"constant {value!r}")
        return repr(value)
