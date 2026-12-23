"""Natural-language understanding. Deterministic rules work offline; an LLM (if configured) is only a fallback
classifier. Output is a small set of typed actions that the orchestrator/planner apply deterministically."""
from __future__ import annotations

import re

from . import llm

SCENARIO_RULES = [
    ("sweep", r"(how does|effect of|affect|impact of|sweep).*exposure|exposure.*(affect|effect|sweep|trade)"),
    ("clearest", r"(clearest|sharpest|best possible|highest quality|best image|clearest possible)"),
    ("blur", r"blur|out of focus|unfocused|why does this image|improve.*(focus|sharp)"),
    ("investigate", r"(scan|survey).*(sample|slide)|unusual|suspicious|abnormal|investigate.*(region|cell|structure)|identify.*(cell|structure)"),
]
ODMR_SCENARIO_RULES = [
    ("odmr_power", r"laser.*(power|optimi)|optimi.*(laser|power)|power.*(effect|affect|broaden)|sensitiv"),
    ("odmr_safe", r"(clearest|best possible|cleanest|highest quality).*(spectrum|signal)|detector|damage"),
    ("odmr_find", r"resonance|find.*(dip|peak)|bias field|magnetic field|odmr|fit|lorentz|nv"),
]
SEM_SCENARIO_RULES = [
    ("sem_dwell", r"(dwell|scan time|scan speed|noise).*(affect|effect|sweep|trade|vs)|how does (dwell|scan)"),
    ("sem_safe", r"(clearest|best possible|highest quality|clean).*(image)|beam.?sensitive|beam damage"),
    ("sem_focus", r"astigmat|stigmat|blur|out of focus|sharpen|focus"),
]
SCENARIO_NAMES = {"odmr_find": "ODMR: find the resonances and fit the field", "odmr_power": "ODMR: optimise laser power for sensitivity", "odmr_safe": "ODMR: clearest spectrum (detector safety)",
                  "sem_focus": "SEM: sharpen focus and astigmatism", "sem_dwell": "SEM: dwell time vs noise", "sem_safe": "SEM: clearest image on a beam-sensitive sample",
                  "blur": "Understanding experimental parameters", "investigate": "Autonomous sample investigation",
                  "clearest": "Clearest-image acquisition (safety demo)", "sweep": "Exposure parameter investigation"}
DIRS = {"left": "left", "right": "right", "top": "up", "upper": "up", "up": "up", "bottom": "down", "lower": "down", "down": "down"}


def detect_scenario(text: str, modality: str = "light") -> str | None:
    t = text.lower()
    if modality == "odmr":
        for name, rx in ODMR_SCENARIO_RULES:
            if re.search(rx, t):
                return name
        return None
    if modality == "sem":
        for name, rx in SEM_SCENARIO_RULES:
            if re.search(rx, t):
                return name
        return None
    for name, rx in SCENARIO_RULES:
        if re.search(rx, t):
            return name
    return None


def parse_interventions(text: str) -> list[dict]:
    t = text.lower().strip()
    acts: list[dict] = []
    if re.search(r"\b(stop|abort|cancel)\b", t) and not re.search(r"don'?t stop|do not stop", t):
        acts.append({"kind": "stop", "explain": bool(re.search(r"explain|summar|findings|report|what", t))})
        return acts
    if re.search(r"\bpause\b|hold (on|off)|wait a moment", t):
        acts.append({"kind": "pause"})
    if re.search(r"\b(resume|continue|go on|proceed)\b", t) and not acts:
        acts.append({"kind": "resume"})
    if re.search(r"\b(do not|don't|dont|never|no|avoid)\b[^.]*\b(increas|rais|boost|higher|more)\w*[^.]*illumin|illumin\w*[^.]*(must not|shouldn'?t|should not) (increase|go up)", t):
        acts.append({"kind": "constraint_no_illum"})
    m = re.search(r"(lower|reduc|decreas|shorter|less)\w*[^.]*exposure|exposure[^.]*(lower|shorter|reduc)", t)
    if m:
        n = re.search(r"(\d+(?:\.\d+)?)\s*ms", t)
        acts.append({"kind": "constraint_exposure", "cap_ms": float(n.group(1)) if n else None})
    if re.search(r"skip\w*[^.]*segment", t):
        acts.append({"kind": "skip_segmentation"})
    d = re.search(r"\b(left|right|top|bottom|upper|lower|up|down)\b", t)
    if d and re.search(r"region|area|side|part|instead|move|go|look|investigate", t) and not re.search(r"illumin|exposure", t):
        acts.append({"kind": "redirect", "direction": DIRS[d.group(1)]})
    return acts


async def parse_with_llm(text: str) -> list[dict]:
    """Fallback only when the rules matched nothing and an LLM is configured."""
    r = await llm.chat_json(
        "Classify a microscope researcher's message. Return JSON {\"actions\": [{\"kind\": one of pause|resume|stop|constraint_no_illum|"
        "constraint_exposure|skip_segmentation|redirect|none, \"direction\": left|right|up|down (optional), \"cap_ms\": number (optional)}]}. No prose.", text)
    if not r:
        return []
    return [a for a in r.get("actions", []) if a.get("kind") not in (None, "none")]
