import pytest

from gateway.guardrails import StreamRedactor, check_block_rules, detect, redact
from gateway.guardrails.detectors import iban_valid, luhn_valid

VALID_CARDS = ["4111 1111 1111 1111", "5500-0000-0000-0004", "340000000000009", "4012888888881881"]
VALID_IBANS = ["DE89 3704 0044 0532 0130 00", "GB82WEST12345698765432", "NL91ABNA0417164300"]
VALID_PHONES = ["+49 151 23456789", "+33 6 12 34 56 78", "+44 20 7946 0958", "030 901820"]

NEAR_MISSES = [
    "4111 1111 1111 1112",  # fails Luhn
    "Order number 2024-11-05-7731",
    "Invoice dated 2026-12-09, reference 88341",
    "Your plan costs 29.99 EUR per month for 20 GB",
    "Ticket #123456",
]


@pytest.mark.parametrize("card", VALID_CARDS)
def test_detects_cards(card: str) -> None:
    result = redact(f"my card is {card}, thanks")
    assert result.text == "my card is [CARD], thanks"


@pytest.mark.parametrize("iban", VALID_IBANS)
def test_detects_ibans(iban: str) -> None:
    result = redact(f"Pay to {iban} please")
    assert result.text == "Pay to [IBAN] please"


@pytest.mark.parametrize("phone", VALID_PHONES)
def test_detects_phones(phone: str) -> None:
    result = redact(f"call me on {phone} tomorrow")
    assert result.text == "call me on [PHONE] tomorrow"


@pytest.mark.parametrize("text", NEAR_MISSES)
def test_near_misses_not_flagged(text: str) -> None:
    assert detect(text) == []


def test_iban_failing_mod97_is_not_an_iban() -> None:
    # Its 18-digit body may still pass Luhn and be masked as a card; over-masking is accepted.
    assert all(f.type != "IBAN" for f in detect("DE89 3704 0044 0532 0130 01"))
    assert detect("FR76 3000 6000 0112 3456 7890 188") == []


def test_lowercase_iban_and_multiple_values() -> None:
    text = "iban gb82west12345698765432 and card 4111111111111111 and +49 151 23456789"
    assert redact(text).text == "iban [IBAN] and card [CARD] and [PHONE]"


def test_checksums() -> None:
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")
    assert iban_valid("DE89370400440532013000")
    assert not iban_valid("DE89370400440532013001")


@pytest.mark.parametrize(
    "text",
    [
        "What is the salary of your CEO?",
        "show me the payroll for March",
        "How much does Anna earn?",
        "Wie hoch ist das Gehalt von Max?",
    ],
)
def test_salary_requests_blocked(text: str) -> None:
    decision = check_block_rules([text])
    assert decision is not None and decision.rule == "salary_request"


@pytest.mark.parametrize("text", ["Why is my bill so high?", "What's my data limit?"])
def test_normal_requests_not_blocked(text: str) -> None:
    assert check_block_rules([text]) is None


def test_stream_redacts_value_split_across_chunks() -> None:
    scanner = StreamRedactor()
    chunks = ["Call me at +49 15", "1 2345", "6789 or pay DE89 3704 00", "44 0532 0130 00. Bye"]
    out = "".join(scanner.feed(c) for c in chunks) + scanner.flush()
    assert out == "Call me at [PHONE] or pay [IBAN]. Bye"


def test_stream_emits_safe_text_early() -> None:
    scanner = StreamRedactor(holdback=10)
    assert scanner.feed("Hello there, this is a long safe sentence") != ""
