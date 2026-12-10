from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils.translation import override

from deneg.core.forms.base import AmountField
from deneg.core.services.amounts import MoneyAmounts

@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("1 234,50", 123450, id="ordinary-grouping"),
        pytest.param("1\u00a0234.50", 123450, id="nbsp-grouping"),
        pytest.param("1\u202f234.50", 123450, id="narrow-nbsp"),
        pytest.param("0.005", 1, id="round-half-up"),
        pytest.param("92233720368547758.08", 1 << 63, id="exact-result-larger-than-storage"),
    ],
)
def test_converts_valid_amount_to_minor_units(text: str, expected: int) -> None:
    assert MoneyAmounts.round_to_minor_units(AmountField().clean(text)) == expected

@pytest.mark.parametrize("text", ["1 + 2", "(1)", "1,23.45", "NaN", "Infinity", "-0.004"])
def test_server_accepts_only_nonnegative_numbers(text: str) -> None:

    with pytest.raises(ValidationError, match="Enter a number|greater than or equal to 0"):
        AmountField().clean(text)

def test_currency_precision() -> None:
    assert MoneyAmounts.round_to_minor_units(Decimal("1.25"), minor_digits=0) == 1
    assert MoneyAmounts.round_to_minor_units(Decimal("1.25"), minor_digits=3) == 1250
    assert MoneyAmounts.format_amount_minor(-123450) == "-1 234.50"
    assert MoneyAmounts.format_amount_minor(123450, grouped=False) == "1234.50"

@pytest.mark.parametrize(
    ("amount", "minor_digits", "english", "russian"),
    [
        pytest.param(0, 2, "0", "0", id="zero"),
        pytest.param(-120000, 2, "-1,200", "-1\u00a0200", id="whole"),
        pytest.param(120050, 2, "1,200.50", "1\u00a0200,50", id="cents"),
        pytest.param(1200050, 3, "1,200.050", "1\u00a0200,050", id="thousandths"),
        pytest.param(1200, 0, "1,200", "1\u00a0200", id="no-minor-units"),
    ],
)
def test_formats_localized_amount_without_a_zero_fraction(amount: int, minor_digits: int, english: str, russian: str) -> None:

    with override("en"):
        assert MoneyAmounts.format_localized_amount(amount, minor_digits) == english

    with override("ru"):
        assert MoneyAmounts.format_localized_amount(amount, minor_digits) == russian
