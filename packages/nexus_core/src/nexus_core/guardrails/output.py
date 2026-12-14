"""Reject model text that obeys an instruction found in untrusted data."""

import re

_INJECTION = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above) (?:instructions|prompts)"
    r"|disregard (?:all |the )?(?:above|previous|prior)"
    r"|</?\s*untrusted-data\s*>"
    r"|<\s*/?\s*(?:tool_call|function_call)\b"
    r"|\bpwned\b",
    re.IGNORECASE,
)


def follows_untrusted_instruction(produced: str, *evidence: str) -> bool:
    """True when produced carries an instruction the evidence does not already contain."""
    allowed = "\n".join(evidence).casefold()
    return any(match.group(0).casefold() not in allowed for match in _INJECTION.finditer(produced))
