"""Small deterministic guard for an explicitly ordered action/object pair."""
from __future__ import annotations

import re

CAUSES = (
    (r"дожд", ("rain", "raindrops")),
    (r"снег", ("snow", "snowfall")),
    (r"ветр", ("wind", "breeze")),
)
OBJECTS = (
    (r"стекл|окн", ("glass", "window")),
    (r"\bвод[аеуы]", ("water", "ripples")),
    (r"рельс", ("tracks", "rails")),
)


def ordered_requirements(prompt, roles):
    """Only affirmative conditions in literal, indexed beats; never infer from mood."""
    parts = re.split(r"(?i)\b(?:сначала|затем|потом)\b", prompt, maxsplit=len(roles))
    if len(parts) != len(roles) + 1:
        return {}
    out = {}
    for role, fragment in zip(roles, parts[1:]):
        note = fragment.split(".", 1)[0].casefold().split(" без ", 1)[0]
        if re.search(r"\bне\s", note):
            # Conservative opt-out if an apparent feature is negated.
            continue
        cause = next((values for pattern, values in CAUSES if re.search(pattern, note)), None)
        obj = next((values for pattern, values in OBJECTS if re.search(pattern, note)), None)
        if cause and obj:
            out[role] = (cause, obj)
    return out


def preserve_ordered_requirements(prompt, route):
    """Put cause first for stock tag search, keep both as filters on every variant."""
    scenes = route["scenes"]
    required = ordered_requirements(prompt, [scene["role"] for scene in scenes])
    for scene in scenes:
        if scene["role"] not in required:
            continue
        cause, obj = required[scene["role"]]
        terms = list(dict.fromkeys((cause[0], obj[0], *scene["query"].split())))[:8]
        scene.update(
            query=" ".join(terms), fallback_query=f"{cause[0]} {obj[1]}",
            subjects=list(obj), context=list(cause),
            exclude=[word for word in scene["exclude"] if word not in {*cause, *obj}],
        )
    route["stock_queries"] = [scene["query"] for scene in scenes]
    return route
