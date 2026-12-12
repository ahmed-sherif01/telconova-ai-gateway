from gateway.guardrails.detectors import MAX_PATTERN_CHARS, Finding, detect
from gateway.guardrails.redactor import apply_findings


class StreamRedactor:
    """Redacts streamed text while holding back the tail that might start a sensitive value.

    Any value is at most MAX_PATTERN_CHARS long, so a value starting before the hold-back
    window is already complete in the buffer. Already-emitted text is kept as left context
    so detectors see real word boundaries at the start of the pending text.
    """

    def __init__(self, holdback: int = MAX_PATTERN_CHARS) -> None:
        self.holdback = holdback
        self._context = ""
        self._pending = ""
        self.findings: list[Finding] = []

    def feed(self, chunk: str) -> str:
        self._pending += chunk
        if len(self._pending) <= self.holdback:
            return ""
        return self._emit(len(self._pending) - self.holdback)

    def flush(self) -> str:
        return self._emit(len(self._pending)) if self._pending else ""

    def _emit(self, cut: int) -> str:
        offset = len(self._context)
        window = self._context + self._pending
        # A hit that began in already-emitted text is clipped and its pending part masked.
        findings = [
            Finding(f.type, max(f.start - offset, 0), f.end - offset, f.rule)
            for f in detect(window)
            if f.end > offset
        ]
        for f in findings:
            if f.start < cut < f.end:
                cut = f.end
        emitted = [f for f in findings if f.end <= cut]
        self.findings.extend(emitted)
        out = apply_findings(self._pending[:cut], emitted)
        self._context = (self._context + self._pending[:cut])[-self.holdback :]
        self._pending = self._pending[cut:]
        return out
