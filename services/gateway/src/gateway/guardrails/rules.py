import re
from dataclasses import dataclass

SALARY_REFUSAL = (
    "Sorry, I can't help with salary or payroll information. "
    "I can help with your bill, balance, plan, limits or a quote."
)

_SALARY_RE = re.compile(
    r"\b(salar(y|ies|io|is)|wages?|payroll|pay\s?slips?|paycheck|remuneration|"
    r"gehalt|geh[äa]lter|salaire|stipendio|sueldo)\b"
    r"|\bhow much (does|do|did) \w+(\s\w+)? (earn|make|get paid)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class BlockDecision:
    rule: str
    message: str


def check_block_rules(texts: list[str]) -> BlockDecision | None:
    for text in texts:
        if _SALARY_RE.search(text):
            return BlockDecision(rule="salary_request", message=SALARY_REFUSAL)
    return None
