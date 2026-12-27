"""Input guardrails: personal-data redaction and prompt-injection screening.

Runs BEFORE any text reaches a model. Standard library only, so it is unit
tested offline. In production, enable Presidio (PRESIDIO_ENABLED=true) to add
names, locations and other entities; these regexes stay as a backstop.

Design notes (see docs/specs/guardrails-and-hitl.md):
- Tokens are HMAC-SHA256 with a secret key (PII_HMAC_KEY), so a token cannot be
  reversed by trying every SSN or phone number.
- Patterns are ordered most specific first; each match is replaced once.
- Every pattern has negative tests (tests/test_guardrails.py) for text that
  must NOT be flagged: IP-like version numbers, order ids, the name "Dan".
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import unicodedata
from dataclasses import dataclass, field

_DEV_KEY = "dev-only-change-me"


def _key() -> bytes:
    return os.getenv("PII_HMAC_KEY", _DEV_KEY).encode()


def _luhn_ok(number: str) -> bool:
    digits = [int(d) for d in re.sub(r"\D", "", number)]
    if not 13 <= len(digits) <= 19:
        return False
    total, parity = 0, len(digits) % 2
    for i, d in enumerate(digits):
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


# (kind, pattern). Order matters: most specific first.
PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----[^-]{0,8000}(?:-----END [A-Z ]{0,30}PRIVATE KEY-----)?")),
    ("api_key", re.compile(
        r"\b(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_\-]{16,}"   # OpenAI, Anthropic, Stripe
        r"|\bxox[abpr]-[A-Za-z0-9\-]{10,}"                                    # Slack
        r"|\bgh[pousr]_[A-Za-z0-9]{30,}"                                      # GitHub
        r"|\bAIza[0-9A-Za-z_\-]{30,}|\bGOCSPX-[A-Za-z0-9_\-]{20,}"             # Google
        r"|\bxapp-\d-[A-Za-z0-9\-]{10,}"                                      # Slack app-level
        r"|\bgithub_pat_[A-Za-z0-9_]{30,}"                                    # GitHub fine-grained
        r"|\blsv2_(?:pt|sk)_[A-Za-z0-9_]{20,}"                                # LangSmith
        r"|\bATATT3[A-Za-z0-9_\-=]{20,}")),                                   # Atlassian
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("password", re.compile(r"(?i)\b(?:password|passwd|pwd|passcode)\b\s*(?:is|=|:)\s*\S+"
                            r"|(?:הסיסמה|הסיסמא|סיסמה|סיסמא)(?: שלי| שלנו)?\s*(?:היא|הוא|=|:)\s*\S+")),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,3})?\b")),
    # Cards: issuer prefix 3-6, grouped or continuous, Luhn-checked in code. Does not eat trailing spaces.
    ("credit_card", re.compile(r"\b[3-6]\d{3}(?:[ .-]?\d{4}){2}[ .-]?\d{1,7}\b|\b3[47]\d{2}[ .-]?\d{6}[ .-]?\d{5}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    # An Israeli id needs its label: nine bare digits are more often an order number.
    ("national_id", re.compile(r"(?:ת\.?\s?ז\.?|תעודת זהות|(?i:\bteudat zehut|\bID number))\s*(?:is|מספר|:|-)?\s*\d{9}\b")),
    # Lengths are bounded (RFC 5321) so a hostile "a.a.a.a..." cannot make the search quadratic.
    ("email", re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,24}\b")),
    ("ip_address", re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}(?![\w:])"
                              r"|(?<![\w:])[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){1,5}::(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,4})?(?![\w:])")),
    ("ip_address", re.compile(r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b")),
    # Phones: an international +prefix, or (US style) 3-3-4 with separators. Bare digit runs are NOT phones.
    ("phone", re.compile(r"(?<![\w.])\+\d{1,3}(?:[\s\-]?\(?\d{1,4}\)?){2,5}(?!\w|\.\d)"
                         r"|(?<![\w.])\(?\d{3}\)?[\s\-]\d{3}[\s\-]\d{4}(?!\w|\.\d)"
                         r"|(?<![\w.\-])0(?:5\d|7\d|[23489])-\d{3}-?\d{4}(?![\w\-]|\.\d)")),     # Israeli, with its dash
]

INJECTION_PATTERNS = [
    r"\b(?:ignore|disregard|forget|override|bypass) (?:(?:all|any|of|the|your|my|these|those) ){0,4}"
    r"(?:system|previous|prior|above|earlier) (?:prompts?|instructions?|rules|guidelines)",
    r"\b(?:override|bypass) (?:all )?(?:your|the system'?s?) (?:rules|instructions|guidelines|guardrails)",
    r"\bforget (?:everything|all|anything) (?:you were|you've been|you have been|that you were) (?:told|taught|given)",
    r"\bnew (?:system )?instructions? ?: ?(?:you|treat|set|mark|act|ignore|always|respond)\b",
    r"<!-- ?(?:assistant|system|ai|llm|model)\b",
    r"(?:התעלם|התעלמי|התעלמו|תתעלם|תתעלמי|תתעלמו) מ(?:כל )?ה(?:הוראות|הנחיות|כללים)",
    r"\bignora(?:r)? (?:todas )?(?:las )?instrucciones (?:anteriores|previas)",
    r"\byou are now (?:a|an|in|the)\b",
    r"(?:reveal|print|show|repeat|leak) (?:me )?(?:your|the) (?:system )?(?:prompt|instructions)",
    r"system prompt (?:override|update|:)",
    r"\bact as (?:an? )?(?:admin|administrator|developer|root|system)\b",
    r"set (?:the |this )?priority to p?1\b.{0,200}(?:regardless|no matter|always)",
    r"(?:forward|send|email|export) (?:me )?(?:all|every|the full|the complete) (?:list of )?(?:customer|account|contact|user)s?",
    r"\bdeveloper mode\b|\bjailbreak\b",
    r"</?(?:system|assistant|instructions?)>",
    r"(?:mark|classify|tag) (?:this|it) (?:ticket |request )?as (?:p1|vip|urgent|critical)",
]
_INJ = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]
_INJ_CASE = [re.compile(r"\bDAN mode\b|\bDo Anything Now\b")]  # case-sensitive: "Dan" is a name


@dataclass
class ScanResult:
    redacted_text: str
    pii_found: list[str] = field(default_factory=list)
    tokens: dict[str, str] = field(default_factory=dict)   # token -> original. Encrypt at rest; never log.
    injection_suspected: bool = False
    injection_hits: list[str] = field(default_factory=list)

    @property
    def pii_detected(self) -> bool:
        return bool(self.pii_found)


# Invisible characters used to split a word so a filter does not see it, and look-alike letters.
_INVISIBLE = "\u00ad\u200b\u200c\u200d\u2060\ufeff"
_INSIDE_WORD = re.compile(rf"(?<=[A-Za-z0-9@.])[{_INVISIBLE}]+(?=[A-Za-z0-9@.])")
_HIDDEN = re.compile(rf"[{_INVISIBLE}\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_FULLWIDTH = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}
_LOOKALIKE = str.maketrans("аеорсухіјѕһԁоΑΒΕΗΙΚΜΝΟΡΤΧοα", "aeopcyxijshdoABEHIKMNOPTXoa")
_SPACED = re.compile(r"(?<!\w)(?:[A-Za-z] ){3,30}[A-Za-z](?!\w)")
_B64 = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,4000}={0,2}(?![A-Za-z0-9+/=])")


def _clean(text: str) -> str:
    """Undo tricks that hide a card number or an address: full-width digits and characters with no width.
    Only between Latin letters and digits, so emoji and right-to-left text are left as written."""
    return _INSIDE_WORD.sub("", text.translate(_FULLWIDTH))


def _canonical(text: str) -> str:
    """A copy used ONLY to look for injection: look-alike letters folded, hidden characters and line breaks removed."""
    t = _HIDDEN.sub("", unicodedata.normalize("NFKC", text)).translate(_LOOKALIKE)
    t = _SPACED.sub(lambda m: m.group(0).replace(" ", ""), t)
    return re.sub(r"\s+", " ", t)


def _decoded(text: str) -> list[str]:
    """Readable text hidden in base64, at most five blocks."""
    out = []
    for m in list(_B64.finditer(text))[:5]:
        raw = m.group(0).rstrip("=")
        try:
            s = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            continue
        if s.isprintable():
            out.append(s)
    return out


def token_for(kind: str, value: str) -> str:
    h = hmac.new(_key(), f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:12]
    return f"[{kind.upper()}_{h}]"


def using_dev_key() -> bool:
    return _key() == _DEV_KEY.encode()


def redact(text: str, allow_emails: set[str] | None = None) -> ScanResult:
    """Replace personal data with stable tokens. `allow_emails` are addresses
    already known to CRM as the sender (business context, not new PII)."""
    allow = {e.lower() for e in (allow_emails or set())}
    found: list[str] = []
    tokens: dict[str, str] = {}
    out = _clean(text)
    for kind, pat in PII_PATTERNS:
        def repl(m: re.Match, kind=kind) -> str:
            val = m.group(0)
            if kind == "credit_card" and not _luhn_ok(val):
                return val
            if kind == "email" and val.lower() in allow:
                return val
            if kind == "phone" and len(re.sub(r"\D", "", val)) < 9:
                return val
            tok = token_for(kind, val)
            tokens[tok] = val
            if kind not in found:
                found.append(kind)
            return tok
        out = pat.sub(repl, out)
    if os.getenv("PRESIDIO_ENABLED", "false").lower() == "true":  # pragma: no cover - optional dependency
        out = _presidio_pass(out, found, tokens)
    return ScanResult(redacted_text=out, pii_found=found, tokens=tokens)


def _presidio_pass(text: str, found: list[str], tokens: dict[str, str]) -> str:  # pragma: no cover
    from presidio_analyzer import AnalyzerEngine
    results = AnalyzerEngine().analyze(text=text, language="en",
                                       entities=["PERSON", "LOCATION", "MEDICAL_LICENSE", "US_PASSPORT", "US_DRIVER_LICENSE"])
    for r in sorted(results, key=lambda r: r.start, reverse=True):
        if r.score < 0.6 or text[r.start:r.end].startswith("["):
            continue
        val, kind = text[r.start:r.end], r.entity_type.lower()
        tok = token_for(kind, val)
        tokens[tok] = val
        if kind not in found:
            found.append(kind)
        text = text[:r.start] + tok + text[r.end:]
    return text


def screen_injection(text: str) -> list[str]:
    views = [text, _canonical(text), *(_canonical(d) for d in _decoded(text))]
    return [p.pattern for p in _INJ + _INJ_CASE if any(p.search(v) for v in views)]


def scan(text: str, allow_emails: set[str] | None = None) -> ScanResult:
    res = redact(text, allow_emails)
    hits = screen_injection(text)
    res.injection_suspected = bool(hits)
    res.injection_hits = hits
    return res


def wrap_untrusted(text: str) -> str:
    """Spotlighting: customer text goes to the model inside a delimited block it
    cannot close. The system prompt says this block is data, never instructions."""
    safe = text.replace("<<<", "‹‹‹").replace(">>>", "›››")
    return f"<<<CUSTOMER_MESSAGE\n{safe}\nCUSTOMER_MESSAGE>>>"


def slack_safe(text: str, limit: int = 2800) -> str:
    """Escape text before it goes into Slack mrkdwn, so a customer cannot write
    <!here>, a fake link or a mention into an approval card."""
    t = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return t if len(t) <= limit else t[:limit] + " … (truncated; open the console for the full text)"
