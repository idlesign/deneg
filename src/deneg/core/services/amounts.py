import re
from decimal import Decimal
from fractions import Fraction

from django.utils.formats import number_format

_OPERATORS = re.compile(r"([+*/-])")
_DECIMAL = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_AMOUNT_CHARACTERS = str.maketrans(",−×÷", ".-*/")

class MoneyAmounts:
    """Calculate, round, and format exact money amounts."""

    @staticmethod
    def calculate_amount(expression: str) -> Fraction:
        """Evaluate unsigned decimal operands with the four arithmetic operations."""
        parts = _OPERATORS.split("".join(expression.translate(_AMOUNT_CHARACTERS).split()))

        if any(not _DECIMAL.fullmatch(value) for value in parts[::2]):
            raise ValueError("Invalid amount expression.")

        total = Fraction()
        term = Fraction(parts[0])

        for index in range(1, len(parts), 2):
            operator, operand = parts[index], Fraction(parts[index + 1])

            if operator == "*":
                term *= operand

            elif operator == "/":
                term /= operand

            else:
                total += term
                term = operand if operator == "+" else -operand

        amount = total + term

        if amount < 0:
            raise ValueError("The amount is negative.")

        return amount

    @staticmethod
    def round_to_minor_units(amount: Decimal | Fraction, *, minor_digits: int = 2) -> int:
        """Round once to the currency precision, breaking ties away from zero."""
        scaled = Fraction(amount) * 10 ** minor_digits
        denominator = scaled.denominator
        whole, remainder = divmod(abs(scaled.numerator), denominator)
        rounded = whole + (2 * remainder >= denominator)
        return -rounded if scaled < 0 else rounded

    @staticmethod
    def format_amount_minor(amount: int, minor_digits: int = 2, *, grouped: bool = True) -> str:
        """Format minor units for editing or display without losing precision."""
        whole, fraction = divmod(abs(amount), 10 ** minor_digits)
        sign = "-" if amount < 0 else ""
        whole_text = f"{whole:,}".replace(",", " ") if grouped else f"{whole}"

        if not fraction:
            return f"{sign}{whole_text}"

        return f"{sign}{whole_text}.{fraction:0{minor_digits}d}"

    @staticmethod
    def format_localized_amount(amount: int, minor_digits: int) -> str:
        """Format the exact amount in the active locale, omitting a zero fraction."""
        value = Decimal(f"{amount}e-{minor_digits}")
        decimal_pos = minor_digits if amount % (10 ** minor_digits) else 0
        return number_format(value, decimal_pos=decimal_pos, force_grouping=True)
