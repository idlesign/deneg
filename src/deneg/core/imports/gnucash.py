import gzip
import zlib
from dataclasses import dataclass
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path
from typing import BinaryIO
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import ParseError, iterparse
from defusedxml.common import DefusedXmlException
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

@dataclass(frozen=True, slots=True)
class GnuCashAccount:
    """Keep the source attributes used to import an account or category."""

    name: str
    kind: str
    parent: str
    currency_code: str

@dataclass(frozen=True, slots=True)
class GnuCashOperation:
    """Keep one journal operation with the net movement on each source account."""

    posted_on: date
    entered_at: datetime
    description: str
    movements: dict[str, int]

@dataclass(frozen=True, slots=True)
class GnuCashBook:
    """The accounts and operations read from the file."""

    accounts: dict[str, GnuCashAccount]
    operations: list[GnuCashOperation]

class GnuCashParser:
    """Read the fields deneg needs from a plain or gzip-compressed GnuCash file."""

    currency_code = "RUB"
    _NS = {prefix: f"http://www.gnucash.org/XML/{prefix}" for prefix in ("act", "cmdty", "gnc", "split", "trn", "ts")}
    _BOOK_TAG = f"{{{_NS["gnc"]}}}book"
    _ACCOUNT_TAG = f"{{{_NS["gnc"]}}}account"
    _OPERATION_TAG = f"{{{_NS["gnc"]}}}transaction"

    @classmethod
    def read_gnucash_book(cls, path: Path) -> GnuCashBook:
        """Read a GnuCash XML file, detecting gzip by its header."""

        with path.open("rb") as stream:

            try:

                if stream.peek(2).startswith(b"\x1f\x8b"):

                    with gzip.GzipFile(fileobj=stream) as decoded:
                        return cls._read_xml(decoded)

                return cls._read_xml(stream)

            except DefusedXmlException:
                raise ValidationError(_("GnuCash XML must not contain DTDs or entity declarations.")) from None

            except (ParseError, EOFError, gzip.BadGzipFile, zlib.error):
                raise ValidationError(_("Read a valid GnuCash XML or gzip file.")) from None

    @classmethod
    def _read_xml(cls, stream: BinaryIO) -> GnuCashBook:
        parents: list[Element] = []
        accounts: dict[str, GnuCashAccount] = {}
        operations: list[GnuCashOperation] = []
        book = None

        for event, element in iterparse(stream, events=("start", "end"), forbid_dtd=True):

            if event == "start":

                if element.tag == cls._BOOK_TAG:

                    if book is not None:
                        raise ValidationError(_("Import one GnuCash book at a time."))

                    book = element

                parents.append(element)
                continue

            parents.pop()

            if not parents or parents[-1] is not book:
                continue

            if element.tag == cls._ACCOUNT_TAG:
                key = cls._read_text(element, "act:id")

                if not key or key in accounts:
                    raise ValidationError(_("A GnuCash account identifier is missing or repeated."))

                accounts[key] = GnuCashAccount(
                    name=cls._read_text(element, "act:name"),
                    kind=cls._read_text(element, "act:type"),
                    parent=cls._read_text(element, "act:parent"),
                    currency_code=cls._read_text(element, "act:commodity/cmdty:id"),
                )

            elif element.tag == cls._OPERATION_TAG:
                operations.append(cls._read_operation(element))

            book.remove(element)

        if book is None:
            raise ValidationError(_("No GnuCash book was found in the XML document."))

        return GnuCashBook(accounts=accounts, operations=operations)

    @classmethod
    def _read_operation(cls, element: Element) -> GnuCashOperation:
        currency = cls._read_text(element, "trn:currency/cmdty:id")

        if currency != cls.currency_code:
            raise ValidationError(_("The GnuCash book uses an unsupported currency or commodity. Only RUB is supported."))

        movements: dict[str, int] = {}

        for split in element.findall("trn:splits/trn:split", cls._NS):
            account = cls._read_text(split, "split:account")
            value = cls._read_minor_units(cls._read_text(split, "split:value"))
            quantity = cls._read_text(split, "split:quantity")

            if quantity and cls._read_minor_units(quantity) != value:
                raise ValidationError(_("The GnuCash posting changes currency or commodity. Only RUB is supported."))

            movements[account] = movements.get(account, 0) + value

        if sum(movements.values()):
            raise ValidationError(_("A GnuCash operation is not balanced."))

        posted_at = cls._read_timestamp(element, "trn:date-posted")
        return GnuCashOperation(
            posted_on=posted_at.date(),
            entered_at=cls._read_timestamp(element, "trn:date-entered", default=posted_at),
            description=element.findtext("trn:description", default="", namespaces=cls._NS),
            movements=movements,
        )

    @classmethod
    def _read_text(cls, element: Element, path: str) -> str:
        return element.findtext(path, default="", namespaces=cls._NS).strip()

    @classmethod
    def _read_timestamp(cls, element: Element, path: str, *, default: datetime | None = None) -> datetime:
        text = cls._read_text(element, f"{path}/ts:date")

        if not text and default is not None:
            return default

        if "T" not in text:
            text = text.replace(" ", "T", 1)

        try:
            instant = datetime.fromisoformat(text.replace(" ", ""))
            nanoseconds = cls._read_text(element, f"{path}/ts:ns")

            if nanoseconds and not instant.microsecond:
                instant = instant.replace(microsecond=int(nanoseconds) // 1000)

        except ValueError:
            raise ValidationError(_("A GnuCash operation has an invalid date or time zone.")) from None

        return instant if instant.tzinfo else timezone.make_aware(instant)

    @staticmethod
    def _read_minor_units(text: str) -> int:
        numerator, separator, denominator = text.partition("/")

        try:
            amount = Fraction(int(numerator), int(denominator) if separator else 1) * 100

        except (ValueError, ZeroDivisionError):
            raise ValidationError(_("A GnuCash posting has an invalid fractional amount.")) from None

        if amount.denominator != 1:
            raise ValidationError(_("A GnuCash posting is not an exact number of kopeks."))

        return amount.numerator
