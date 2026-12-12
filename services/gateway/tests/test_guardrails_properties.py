import string

from hypothesis import given, settings
from hypothesis import strategies as st

from gateway.guardrails import StreamRedactor, redact
from gateway.guardrails.detectors import IBAN_LENGTHS, find_cards, luhn_valid

SAFE_ALPHABET = string.ascii_letters + " .,!?"
filler = st.text(alphabet=SAFE_ALPHABET, max_size=40)


def _luhn_complete(prefix: str) -> str:
    for check in "0123456789":
        if luhn_valid(prefix + check):
            return prefix + check
    raise AssertionError("unreachable")


@st.composite
def cards(draw: st.DrawFn) -> str:
    length = draw(st.integers(13, 19))
    prefix = draw(st.sampled_from("3456")) + draw(
        st.text(alphabet=string.digits, min_size=length - 2, max_size=length - 2)
    )
    return _luhn_complete(prefix)


@st.composite
def ibans(draw: st.DrawFn) -> str:
    country = draw(st.sampled_from(sorted(IBAN_LENGTHS)))
    bban = draw(
        st.text(
            alphabet=string.digits,
            min_size=IBAN_LENGTHS[country] - 4,
            max_size=IBAN_LENGTHS[country] - 4,
        )
    )
    numeric = "".join(str(int(c, 36)) for c in bban + country + "00")
    check = 98 - int(numeric) % 97
    return f"{country}{check:02d}{bban}"


def _group(value: str, sep: str) -> str:
    return sep.join(value[i : i + 4] for i in range(0, len(value), 4))


@settings(max_examples=150)
@given(before=filler, card=cards(), after=filler, sep=st.sampled_from(["", " ", "-"]))
def test_any_valid_card_is_redacted(before: str, card: str, after: str, sep: str) -> None:
    text = f"{before} {_group(card, sep)} {after}"
    out = redact(text).text
    assert card not in out.replace(" ", "").replace("-", "")
    assert "[CARD]" in out


@settings(max_examples=150)
@given(before=filler, iban=ibans(), after=filler, spaced=st.booleans())
def test_any_valid_iban_is_redacted(before: str, iban: str, after: str, spaced: bool) -> None:
    shown = _group(iban, " ") if spaced else iban
    out = redact(f"{before} {shown} {after}").text
    assert iban not in out.replace(" ", "")
    assert "[IBAN]" in out


@settings(max_examples=150)
@given(digits=st.text(alphabet=string.digits, min_size=13, max_size=19))
def test_card_detector_requires_luhn(digits: str) -> None:
    assert bool(find_cards(digits)) == luhn_valid(digits)


@settings(max_examples=100, deadline=None)
@given(
    before=filler,
    iban=ibans(),
    middle=filler,
    card=cards(),
    cuts=st.lists(st.integers(1, 12), min_size=1, max_size=30),
)
def test_stream_matches_batch_and_never_leaks(
    before: str, iban: str, middle: str, card: str, cuts: list[int]
) -> None:
    text = f"{before} {iban} {middle} {card} end"
    scanner = StreamRedactor()
    out, pos, i = [], 0, 0
    while pos < len(text):
        step = cuts[i % len(cuts)]
        out.append(scanner.feed(text[pos : pos + step]))
        pos, i = pos + step, i + 1
    out.append(scanner.flush())
    streamed = "".join(out)
    assert iban not in streamed and card not in streamed
    assert streamed == redact(text).text
