"""Deterministic scientific spot-checks for narration and claim text (§9.4/§7.4).

Bounded by design: it verifies only what it can prove —

* canonical physical relations from a curated identity table are checked
  against the text's own equation (normalized comparison);
* statements of well-known physical constants are checked against their
  CODATA values within tolerance (provably wrong values FAIL);
* anything else that looks like a relation or an unrecognised scientific
  claim is escalated to human REVIEW, never silently passed and never
  guessed at.

It never rewrites content, never invents evidence, and only FAILs on
statements it can prove wrong. This is the machine-checkable fraction of
mission §9.4 ("equations remain correct"); chart/data agreement and full
dimensional analysis remain human/deferred items.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- canonical relations ----------------------------------------------------
# Keys are normalized equation strings: lowercase, all whitespace removed.
_IDENTITIES: dict[str, str] = {
    "f=ma": "Newton's second law",
    "f=dp/dt": "Newton's second law (momentum form)",
    "e=mc^2": "mass–energy equivalence",
    "p=mv": "momentum",
    "ke=1/2mv^2": "kinetic energy",
    "ke=0.5mv^2": "kinetic energy",
    "pe=mgh": "gravitational potential energy",
    "v=u+at": "constant-acceleration kinematics",
    "s=ut+1/2at^2": "constant-acceleration kinematics (distance)",
    "s=ut+0.5at^2": "constant-acceleration kinematics (distance)",
    "v^2=u^2+2as": "kinematics (velocity–displacement)",
    "w=fd": "work",
    "w=fdcosθ": "work with angle",
    "p=w/t": "power",
    "p=fv": "power (force × velocity)",
    "vi=ir": "Ohm's law",
    "v=ir": "Ohm's law",
    "pv=nrt": "ideal gas law",
    "ke=1/2kx^2": "spring potential energy",
    "ke=0.5kx^2": "spring potential energy",
    "f=kv^2": "quadratic drag scaling",
    "e=hf": "photon energy",
    "e=1/2cv^2": "capacitor energy",
    "e=0.5cv^2": "capacitor energy",
    "t=2π√(l/g)": "simple pendulum period",
    "t=2pi√(l/g)": "simple pendulum period",
}

# --- known constants --------------------------------------------------------
# (name pattern, canonical value, unit, relative tolerance)
@dataclass(frozen=True)
class _Constant:
    pattern: str
    value: float
    unit: str
    tolerance: float
    label: str


_CONSTANTS: tuple[_Constant, ...] = (
    _Constant(r"speed of light", 2.998e8, "m/s", 0.02, "speed of light"),
    _Constant(r"planck(?:'s)?\s+constant", 6.626e-34, "J·s", 0.02, "Planck constant"),
    _Constant(r"gravitational\s+constant", 6.674e-11, "N·m²/kg²", 0.02,
              "gravitational constant"),
    _Constant(r"avogadro(?:'s)?\s+(?:number|constant)", 6.022e23, "/mol", 0.02,
              "Avogadro constant"),
    _Constant(r"elementary\s+charge|charge\s+of\s+(?:an\s+)?electron", 1.602e-19,
              "C", 0.02, "elementary charge"),
    _Constant(r"electron\s+mass", 9.109e-31, "kg", 0.02, "electron mass"),
    _Constant(r"boltzmann(?:'s)?\s+constant", 1.381e-23, "J/K", 0.02,
              "Boltzmann constant"),
    # Surface gravity is quoted as 9.8 or 9.81 everywhere; allow that spread.
    _Constant(r"acceleration\s+(?:due\s+to\s+)?gravity|gravity\s+on\s+earth|"
              r"g\s*=\s*9", 9.807, "m/s²", 0.01, "gravitational acceleration"),
    _Constant(r"speed\s+of\s+sound", 343.0, "m/s", 0.06, "speed of sound (20 °C)"),
)

# Numbers may be written 3e8, 3×10^8, 3 x 10^8, 3*10^8 …
_NUMBER = r"(-?\d+(?:\.\d+)?)\s*(?:[×x*]\s*10\s*(?:\^|\*\*)?\s*(-?\d+)|[eE](-?\d+))?"
_NUMBER_RE = re.compile(_NUMBER)

# Candidate relations: "F = ma", "E = mc^2", "v = u + at" …
_RELATION_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9]{0,12}(?:\s*\^\s*\d+|²|³)?)\s*=\s*"
    r"([A-Za-z0-9][A-Za-z0-9\s*/^+\-–—.()√πθλωΔΔ₀-₉²³]*)"
)

# Guard: skip obvious non-equations ("Title = x" never appears in narration,
# but list-style text like "id = 5" or urls do).
_SKIP_LEFT = {"http", "https", "url", "id", "name", "key", "value", "true", "false"}

# An equation's internal spaces only sit around operators ("u + at"); prose
# continues as bare letter-space-letter runs ("ma connects force"). Cut the
# right side at the first such run so only the relation itself is kept.
_PROSE_CUT = re.compile(r"(?<=[A-Za-z0-9²³.)])\s+(?=[A-Za-z(])")


@dataclass
class ScienceVerification:
    status: str = "PASS"                      # PASS | REVIEW | FAIL
    verified: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"status": self.status, "verified": self.verified,
                "review": self.review, "issues": self.issues,
                "evidence": self.evidence}


def _normalize_relation(left: str, right: str) -> str:
    text = f"{left}={right}".lower()
    text = text.replace("−", "-").replace("**", "^").replace(" ", "")
    text = text.replace("²", "^2").replace("³", "^3")
    # ½ → 1/2 for "½mv²" style
    text = text.replace("½", "1/2")
    # mc2 → mc^2 (letter followed by exponent digit); "1/2" is untouched
    text = re.sub(r"([a-z])(\d)", r"\1^\2", text)
    return text


def _parse_number(raw: str) -> float | None:
    match = _NUMBER_RE.fullmatch(raw.strip().replace(" ", ""))
    if not match:
        # allow trailing unit glued on, e.g. "3×10^8m/s"
        return None
    base = float(match.group(1))
    exponent = match.group(2) or match.group(3)
    if exponent:
        base *= 10.0 ** int(exponent)
    return base


def _number_from_match(match: re.Match) -> float | None:
    base = float(match.group(1))
    exponent = match.group(2) or match.group(3)
    if exponent:
        base *= 10.0 ** int(exponent)
    return base


def extract_relations(text: str) -> list[tuple[str, str, str]]:
    """Return (left, right, raw) triples for equation-like statements."""
    found = []
    for match in _RELATION_RE.finditer(text or ""):
        left, right = match.group(1), match.group(2).strip()
        if left.lower() in _SKIP_LEFT:
            continue
        right = right.rstrip(".,;:!?")
        right = _PROSE_CUT.split(right)[0].strip()
        if not right:
            continue
        # Config-style "x = 1" assignments are not equations.
        if len(left) == 1 and re.fullmatch(r"-?\d+(?:\.\d+)?", right):
            continue
        # A relation needs an operator, a digit/exponent, or juxtaposition
        # multiplication (at least two identifiers, e.g. "ma"); plain words
        # ("x = blue") are not equations.
        if not (re.search(r"[*/^+\-–—√]|²|³|\d", right)
                or len(re.findall(r"[A-Za-z]", right)) >= 2):
            continue
        found.append((left, right, match.group(0).strip()))
    return found


def extract_constant_claims(text: str) -> list[tuple[str, float, str]]:
    """Return (label, stated_value, unit_hint) for known-constant statements."""
    claims = []
    lowered = text or ""
    for constant in _CONSTANTS:
        for name_match in re.finditer(constant.pattern, lowered, flags=re.IGNORECASE):
            window = lowered[name_match.end(): name_match.end() + 60]
            number_match = _NUMBER_RE.search(window)
            if not number_match:
                # Also accept the constant appearing AFTER its value:
                # "3 × 10^8 m/s is the speed of light"
                prefix = lowered[max(0, name_match.start() - 60): name_match.start()]
                number_match = None
                for candidate in _NUMBER_RE.finditer(prefix):
                    number_match = candidate
            if not number_match:
                continue
            value = _number_from_match(number_match)
            if value is None:
                continue
            claims.append((constant.label, abs(value), constant.unit))
    return claims


def verify_science(text: str) -> ScienceVerification:
    """Verify the machine-checkable scientific content of one text blob."""
    result = ScienceVerification()
    relations = extract_relations(text)
    constant_claims = extract_constant_claims(text)

    for left, right, raw in relations:
        normalized = _normalize_relation(left, right)
        identity = _IDENTITIES.get(normalized)
        if identity:
            result.verified.append(f"{raw} → {identity}")
        else:
            result.review.append(
                f"unrecognised relation {raw!r}; confirm it is correct before release")

    for label, value, unit in constant_claims:
        constant = next((c for c in _CONSTANTS if c.label == label), None)
        if constant is None:
            continue
        relative_error = abs(value - constant.value) / constant.value
        if relative_error > constant.tolerance:
            result.issues.append(
                f"{label} stated as {value:g} {unit}; accepted value is "
                f"{constant.value:g} {unit} (±{constant.tolerance:.0%})")
        else:
            result.verified.append(
                f"{label} ≈ {value:g} {unit} within ±{constant.tolerance:.0%}")

    if result.issues:
        result.status = "FAIL"
    elif result.review:
        result.status = "REVIEW"
    else:
        result.status = "PASS"
    result.evidence = {
        "relations_found": len(relations),
        "constants_checked": len(constant_claims),
        "identities_available": len(_IDENTITIES),
    }
    return result


def verify_texts(texts: list[str]) -> ScienceVerification:
    """Merge verification across narration + claims; worst status wins."""
    merged = ScienceVerification()
    for text in texts:
        part = verify_science(text)
        merged.verified.extend(part.verified)
        merged.review.extend(part.review)
        merged.issues.extend(part.issues)
        for key, value in part.evidence.items():
            if isinstance(value, int):
                merged.evidence[key] = merged.evidence.get(key, 0) + value
    if merged.issues:
        merged.status = "FAIL"
    elif merged.review:
        merged.status = "REVIEW"
    else:
        merged.status = "PASS"
    return merged
