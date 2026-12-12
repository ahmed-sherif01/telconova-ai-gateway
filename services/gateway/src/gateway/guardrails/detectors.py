"""Rule-based PII detectors with checksum validation to keep false positives low."""

import re
from dataclasses import dataclass
from typing import Literal

import phonenumbers

FindingType = Literal["CARD", "IBAN", "PHONE"]

# Upper bound on the raw length of anything we detect, separators included. The streaming
# scanner holds back this many characters so a value split across chunks is still caught.
MAX_PATTERN_CHARS = 48

# ISO 13616 registry lengths for the countries we expect to see.
IBAN_LENGTHS: dict[str, int] = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GI": 23,
    "GL": 18, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21,
    "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MT": 31, "NL": 18, "NO": 15, "PL": 28,
    "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "VA": 22,
}  # fmt: skip

PHONE_REGIONS: tuple[str, ...] = ("DE", "FR", "NL", "ES", "IT", "GB", "IE", "AT", "BE", "PL")

_CARD_RE = re.compile(r"(?<![\dA-Za-z])\d(?:[ -]?\d){12,18}(?![\dA-Za-z])")
_IBAN_START_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2})(\d{2})")


@dataclass(frozen=True, slots=True)
class Finding:
    type: FindingType
    start: int
    end: int
    rule: str


def luhn_valid(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def iban_valid(iban: str) -> bool:
    iban = iban.replace(" ", "").upper()
    if len(iban) < 15 or len(iban) > 34 or not iban.isalnum():
        return False
    expected = IBAN_LENGTHS.get(iban[:2])
    if expected is not None and len(iban) != expected:
        return False
    rearranged = iban[4:] + iban[:4]
    numeric = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(numeric) % 97 == 1


def find_cards(text: str) -> list[Finding]:
    findings = []
    for match in _CARD_RE.finditer(text):
        digits = re.sub(r"[ -]", "", match.group())
        if 13 <= len(digits) <= 19 and luhn_valid(digits):
            findings.append(Finding("CARD", match.start(), match.end(), "card_luhn"))
    return findings


def _scan_iban(text: str, start: int, length: int) -> int | None:
    """Return the end index after collecting `length` alphanumerics, allowing single spaces."""
    count, i = 0, start
    while i < len(text) and count < length:
        ch = text[i]
        if ch.isascii() and ch.isalnum():
            count += 1
        elif ch == " " and count > 0 and i + 1 < len(text) and text[i + 1] != " ":
            pass
        else:
            return None
        i += 1
    if count != length:
        return None
    if i < len(text) and text[i].isascii() and text[i].isalnum():
        return None
    return i


def find_ibans(text: str) -> list[Finding]:
    findings: list[Finding] = []
    pos = 0
    while (match := _IBAN_START_RE.search(text, pos)) is not None:
        country = match.group(1).upper()
        lengths = [IBAN_LENGTHS[country]] if country in IBAN_LENGTHS else range(34, 14, -1)
        found = False
        for length in lengths:
            end = _scan_iban(text, match.start(), length)
            if end is not None and iban_valid(text[match.start() : end]):
                findings.append(Finding("IBAN", match.start(), end, "iban_mod97"))
                pos, found = end, True
                break
        if not found:
            pos = match.start() + 1
    return findings


def find_phones(text: str) -> list[Finding]:
    spans: dict[tuple[int, int], Finding] = {}
    for region in PHONE_REGIONS:
        for match in phonenumbers.PhoneNumberMatcher(
            text, region, leniency=phonenumbers.Leniency.VALID
        ):
            spans.setdefault(
                (match.start, match.end), Finding("PHONE", match.start, match.end, "phone_valid")
            )
    return _drop_overlaps(sorted(spans.values(), key=lambda f: (f.start, -f.end)))


def _drop_overlaps(findings: list[Finding]) -> list[Finding]:
    kept: list[Finding] = []
    for finding in sorted(findings, key=lambda f: (f.start, -(f.end - f.start))):
        if kept and finding.start < kept[-1].end:
            continue
        kept.append(finding)
    return kept


def _mask(text: str, findings: list[Finding]) -> str:
    """Blank out found spans (same length) so later detectors don't re-match their digits."""
    chars = list(text)
    for f in findings:
        chars[f.start : f.end] = "#" * (f.end - f.start)
    return "".join(chars)


def detect(text: str) -> list[Finding]:
    """IBANs first, then cards, then phones, each on text with earlier hits masked."""
    if not text:
        return []
    ibans = find_ibans(text)
    masked = _mask(text, ibans)
    cards = find_cards(masked)
    masked = _mask(masked, cards)
    phones = find_phones(masked)
    return _drop_overlaps(ibans + cards + phones)
