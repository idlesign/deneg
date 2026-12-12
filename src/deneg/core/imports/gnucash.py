import gzip
import zlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from fractions import Fraction
from typing import BinaryIO
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import ParseError, iterparse
from defusedxml.common import DefusedXmlException
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext_lazy as _

_XML_LIMIT_MIB = 128
_CURRENCY_SPACES = {"", "ISO4217", "CURRENCY"}
_UNSET_TIMESTAMP = datetime(1970, 1, 1, tzinfo=UTC)

def _is_currency(code: str, space: str) -> bool:
    return space in _CURRENCY_SPACES and len(code) == 3 and code.isascii() and code.isalpha()

@dataclass(frozen=True, slots=True)
class GnuCashAccount:
    """Keep the source attributes used to import an account or category."""

    name: str
    kind: str
    parent: str
    currency_code: str
    commodity_space: str

    @property
    def uses_currency(self) -> bool:
        return _is_currency(self.currency_code, self.commodity_space)

@dataclass(frozen=True, slots=True)
class GnuCashOperation:
    """Keep one journal operation with the net movement on each source account."""

    posted_on: date
    entered_at: datetime
    description: str
    currency_code: str
    movements: dict[str, Fraction]

@dataclass(frozen=True, slots=True)
class GnuCashBook:
    """The accounts and operations read from the file."""

    accounts: dict[str, GnuCashAccount]
    operations: list[GnuCashOperation]
    currency_fractions: dict[str, int] = field(default_factory=dict)

class _XmlStream:
    """Limit the decoded input size, including when reading gzip."""

    def __init__(self, source: BinaryIO) -> None:
        self._source = source
        self._remaining = _XML_LIMIT_MIB * 1024**2

    def read(self, size: int = -1) -> bytes:
        maximum = self._remaining + 1
        chunk = self._source.read(maximum if size < 0 else min(size, maximum))
        self._remaining -= len(chunk)

        if self._remaining < 0:
            raise ValidationError(_("The GnuCash XML exceeds the %(limit)d MiB size limit.") % {"limit": _XML_LIMIT_MIB})

        return chunk

class GnuCashParser:
    """Read the fields deneg needs from a plain or gzip-compressed GnuCash file."""

    _NS = {prefix: f"http://www.gnucash.org/XML/{prefix}" for prefix in ("act", "cmdty", "gnc", "slot", "split", "trn", "ts")}
    _BOOK_TAG = f"{{{_NS["gnc"]}}}book"
    _ACCOUNT_TAG = f"{{{_NS["gnc"]}}}account"
    _OPERATION_TAG = f"{{{_NS["gnc"]}}}transaction"
    _COMMODITY_TAG = f"{{{_NS["gnc"]}}}commodity"

    @classmethod
    def read_gnucash_book(cls, stream: BinaryIO) -> GnuCashBook:
        """Read a seekable binary stream, detecting gzip by its header."""

        try:
            stream.seek(0)
            compressed = stream.read(2) == b"\x1f\x8b"
            stream.seek(0)

            if compressed:

                with gzip.GzipFile(fileobj=stream) as decoded:
                    return cls._read_xml(_XmlStream(decoded))

            return cls._read_xml(_XmlStream(stream))

        except DefusedXmlException:
            raise ValidationError(_("GnuCash XML must not contain DTDs or entity declarations.")) from None

        except (ParseError, EOFError, gzip.BadGzipFile, zlib.error):
            raise ValidationError(_("Read a valid GnuCash XML or gzip file.")) from None

    @classmethod
    def _read_xml(cls, stream: _XmlStream) -> GnuCashBook:
        parents: list[Element] = []
        accounts: dict[str, GnuCashAccount] = {}
        operations: list[GnuCashOperation] = []
        currency_fractions: dict[str, int] = {}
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
                    currency_code=cls._read_text(element, "act:commodity/cmdty:id").upper(),
                    commodity_space=cls._read_text(element, "act:commodity/cmdty:space").upper(),
                )

            elif element.tag == cls._OPERATION_TAG:
                operations.append(cls._read_operation(element))

            elif element.tag == cls._COMMODITY_TAG:
                cls._read_currency_fraction(element, currency_fractions)

            book.remove(element)

        if book is None:
            raise ValidationError(_("No GnuCash book was found in the XML document."))

        return GnuCashBook(accounts=accounts, operations=operations, currency_fractions=currency_fractions)

    @classmethod
    def _read_currency_fraction(cls, element: Element, fractions: dict[str, int]) -> None:
        code = cls._read_text(element, "cmdty:id").upper()
        space = cls._read_text(element, "cmdty:space").upper()
        raw_fraction = cls._read_text(element, "cmdty:fraction")

        if not raw_fraction or not _is_currency(code, space):
            return

        try:
            fraction = int(raw_fraction)

        except ValueError:
            raise ValidationError(_("GnuCash declares an invalid currency fraction.")) from None

        if fraction < 1:
            raise ValidationError(_("GnuCash declares an invalid currency fraction."))

        if fractions.setdefault(code, fraction) != fraction:
            raise ValidationError(_("GnuCash declares conflicting fractions for %(currency)s.") % {"currency": code})

    @classmethod
    def _read_operation(cls, element: Element) -> GnuCashOperation:
        currency = cls._read_text(element, "trn:currency/cmdty:id").upper()
        space = cls._read_text(element, "trn:currency/cmdty:space").upper()

        if not _is_currency(currency, space):
            raise ValidationError(_("A GnuCash operation must use a three-letter currency code."))

        movements: dict[str, Fraction] = {}

        for split in element.findall("trn:splits/trn:split", cls._NS):
            account = cls._read_text(split, "split:account")
            value = cls._read_amount(cls._read_text(split, "split:value"))
            quantity = cls._read_text(split, "split:quantity")

            if quantity and cls._read_amount(quantity) != value:
                raise ValidationError(_("GnuCash currency exchanges and commodity trades are not supported."))

            movements[account] = movements.get(account, Fraction(0)) + value

        if sum(movements.values()):
            raise ValidationError(_("A GnuCash operation is not balanced."))

        # A GDate slot distinguishes a calendar date from an actual timestamp.
        posted_date = cls._read_text(element, "trn:slots/slot[slot:key='date-posted']/slot:value[@type='gdate']/gdate")
        posted_at = cls._parse_timestamp(posted_date) if posted_date else cls._read_timestamp(element, "trn:date-posted")
        return GnuCashOperation(
            posted_on=posted_at.date(),
            entered_at=cls._read_timestamp(element, "trn:date-entered", default=posted_at),
            description=element.findtext("trn:description", default="", namespaces=cls._NS),
            currency_code=currency,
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

        instant = cls._parse_timestamp(text, nanoseconds=cls._read_text(element, f"{path}/ts:ns"))
        return default if default is not None and instant == _UNSET_TIMESTAMP else instant

    @staticmethod
    def _parse_timestamp(text: str, *, nanoseconds: str = "") -> datetime:

        try:

            if (day := parse_date(text)) is not None:
                instant = datetime.combine(day, timezone.localtime().time().replace(microsecond=0))

            else:
                normalized = text if "T" in text else text.replace(" ", "T", 1)
                instant = datetime.fromisoformat(normalized.replace(" ", ""))

            if nanoseconds and not instant.microsecond:
                instant = instant.replace(microsecond=int(nanoseconds) // 1000)

        except ValueError:
            raise ValidationError(_("A GnuCash operation has an invalid date or time zone.")) from None

        return instant if instant.tzinfo else timezone.make_aware(instant)

    @staticmethod
    def _read_amount(text: str) -> Fraction:
        numerator, separator, denominator = text.partition("/")

        try:
            return Fraction(int(numerator), int(denominator) if separator else 1)

        except (ValueError, ZeroDivisionError):
            raise ValidationError(_("A GnuCash posting has an invalid fractional amount.")) from None
