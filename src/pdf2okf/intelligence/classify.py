"""Document type from vocabulary. A hint for filtering, with a confidence."""

from __future__ import annotations

import re

_SIGNALS: dict[str, dict[str, float]] = {
    "legal": {
        r"\bact\b": 1,
        r"\bclause\b": 2,
        r"\bhereinafter\b": 3,
        r"\bwhereas\b": 3,
        r"\bindemnif": 3,
        r"\bparty\b|\bparties\b": 1.5,
        r"\bagreement\b": 1.5,
        r"\bplaintiff|\bdefendant": 3,
        r"\bliabilit": 1.5,
        r"\bgoverning law\b": 3,
        r"\bshall\b": 0.7,
        r"\bcourt\b": 1.5,
        r"\bnotwithstanding\b": 3,
    },
    "policy": {
        r"\bpolic(?:y|ies)\b": 2,
        r"\bemployees?\b": 2,
        r"\bcode of conduct\b": 3,
        r"\bcompliance\b": 1,
        r"\bdisciplinary\b": 3,
        r"\bstaff\b": 1.5,
        r"\bpurpose and scope\b": 2,
        r"\bacceptable use\b": 3,
        r"\bviolations?\b": 1.5,
    },
    "research": {
        r"\babstract\b": 3,
        r"\bet al\b": 2,
        r"\breferences\b": 1,
        r"\bmethod(?:s|ology)\b": 1.5,
        r"\bhypothes[ie]s\b": 3,
        r"\bexperiments?\b": 2,
        r"\bdoi\b|\barxiv\b": 3,
        r"\bdataset\b": 1.5,
        r"\bwe (?:propose|present|show|find|found)\b": 3,
        r"\brelated work\b": 3,
    },
    "manual": {
        r"\buser (?:manual|guide)\b": 4,
        r"\btroubleshoot": 3,
        r"\bwarranty\b": 2,
        r"\bpress\b": 1.5,
        r"\bstep \d": 2,
        r"\bbutton\b": 2,
        r"\bsafety (?:instructions|warnings?)\b": 3,
        r"\bwarning\b|\bcaution\b": 1,
        r"\bbattery\b|\bpower cord\b": 2,
        r"\binstallation\b": 1,
    },
    "technical": {
        r"\bapi\b": 2,
        r"\bserver\b": 1.5,
        r"\bconfigur": 1.5,
        r"\bendpoint\b": 3,
        r"\bprotocol\b": 2,
        r"\bsoftware\b": 1,
        r"\barchitecture\b": 1.5,
        r"\bdatabase\b": 1.5,
        r"\bspecification\b": 1.5,
        r"\bjson\b|\bhttp\b|\bxml\b": 2,
        r"\bparameters?\b": 1,
        r"\bfirmware\b": 2,
    },
    "government": {
        r"\bministry\b": 3,
        r"\bgovernment\b": 2,
        r"\bgazette\b": 4,
        r"\bnotification\b": 1.5,
        r"\bregist(?:ry|rar|ration)\b": 1.5,
        r"\bdepartment\b": 1,
        r"\bcitizens?\b": 2,
        r"\bstatutory\b": 2,
        r"\bauthority\b": 1.5,
        r"\brepublic\b": 2,
        r"\bapplicants?\b": 1,
        r"\blicen[cs]e\b": 1,
    },
    "business": {
        r"\brevenue\b": 3,
        r"\bquarter(?:ly)?\b": 2,
        r"\binvoice\b": 3,
        r"\bshareholders?\b": 1.5,
        r"\bmarket\b": 1.5,
        r"\bprofit\b": 2.5,
        r"\bproposal\b": 2,
        r"\bcustomers?\b": 1.5,
        r"\bforecast\b": 2.5,
        r"\bstrategy\b": 1.5,
        r"\bfiscal\b|\bebitda\b": 3,
    },
}
_COMPILED = {kind: [(re.compile(p), w) for p, w in signals.items()] for kind, signals in _SIGNALS.items()}


def classify(title: str, text: str) -> tuple[str, float]:
    sample = text[:60_000].casefold()
    heading = title.casefold()
    scores = {
        kind: sum(w * (min(len(p.findall(sample)), 5) + 3 * bool(p.search(heading))) for p, w in signals)
        for kind, signals in _COMPILED.items()
    }
    ranked = sorted(scores.items(), key=lambda item: -item[1])
    best, score = ranked[0]
    if score < 8:
        return "unknown", 0.0
    margin = (score - ranked[1][1]) / score
    return best, round(min(0.95, 0.4 + margin * 0.6), 2)
