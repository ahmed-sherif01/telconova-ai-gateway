from collections import Counter
from dataclasses import dataclass, field

from gateway.guardrails.detectors import Finding, detect


@dataclass(slots=True)
class RedactionResult:
    text: str
    findings: list[Finding] = field(default_factory=list)

    @property
    def counts(self) -> Counter[str]:
        return Counter(f.type for f in self.findings)


def apply_findings(text: str, findings: list[Finding]) -> str:
    out, last = [], 0
    for f in sorted(findings, key=lambda f: f.start):
        out.append(text[last : f.start])
        out.append(f"[{f.type}]")
        last = f.end
    out.append(text[last:])
    return "".join(out)


def redact(text: str) -> RedactionResult:
    findings = detect(text)
    return RedactionResult(apply_findings(text, findings), findings)
