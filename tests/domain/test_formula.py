import pytest

from dcipher.domain.signals.formula import Formula
from dcipher.domain.signals.formula_error import FormulaError


def test_standard_formulas():
    assert Formula("(A*256+B)/4")({"A": 0x1A, "B": 0xF8}) == 1726.0
    assert Formula("A-40")({"A": 130}) == 90.0
    assert Formula("-A + +B")({"A": 1, "B": 3}) == 2.0
    assert Formula("(A >> 4) & 0x0F | 0 ^ 0")({"A": 0xAB}) == 10.0
    assert Formula("A << 1")({"A": 3}) == 6.0
    assert Formula("A // 3 + A % 3 + 2 ** 3")({"A": 10}) == 3 + 1 + 8
    assert Formula("max(A, 1) + min(A, 1) + abs(-A)")({"A": 0}) == 1.0
    assert Formula("map_kpa - baro_kpa").names == {"map_kpa", "baro_kpa"}
    assert Formula("1.5")({}) == 1.5


@pytest.mark.parametrize(
    "text",
    [
        "__import__('os')",
        "A.real",
        "A[0]",
        "lambda: 1",
        "'x'",
        "True",
        "open(A)",
        "max(A, key=B)",
        "A if B else 1",
        "A <",
        "A < B",
    ],
)
def test_rejected(text):
    with pytest.raises(FormulaError):
        Formula(text)


def test_missing_variable():
    with pytest.raises(FormulaError, match="missing"):
        Formula("A+B")({"A": 1})


def test_byte_variables():
    assert Formula.byte_variables(b"\x01\x02\x03") == {"A": 1, "B": 2, "C": 3}
