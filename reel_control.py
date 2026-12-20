"""Reels v4. No media bytes, prompts, credentials or delivery state in Git."""
from pathlib import Path
import hashlib
import json
import logging
import time

from config import BASE_DIR

INDEX = BASE_DIR / "state" / "stock-cache" / "reels-v4"
FRAME_INDEX = BASE_DIR / "state" / "stock-cache" / "reel-frames"
LOG = logging.getLogger("reel_control")
# Reserve enough for one targeted repair after an independent rejection.
REPAIR_TOKENS = 20000
PLAN_PREVIEW_TOKENS = 5000
ADMISSION_FLOOR = 60000


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def available(tracker):
    return min(tracker.remaining_daily_tokens(), tracker.remaining_run_tokens())


def reserve(seconds, title, clips=3):
    # Expected usage, not an entitlement. Keep the hard per-call guards.
    groups = (seconds * 2 + 5) // 5
    critical = (6 + 5 * (clips - 1 + int(title)) + 4) // 5
    return (groups + critical) * 1650 + 2800


def shot_count(prompt: str) -> int | None:
    import re
    # Диапазон «2–8 планов» не задаёт точное количество.
    text = str(prompt or "").casefold()
    units = r"(?:план(?:а|ов)?|клип(?:а|ов)?|сцен(?:а|ы|у)?)\b"
    text = re.sub(rf"\b\d+\s*[-–—]\s*\d+\s*{units}", "", text)
    numbers = {"два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8}
    match = re.search(rf"\b(\d+|{'|'.join(numbers)})\s*{units}", text)
    if not match:
        return None
    return int(match[1]) if match[1].isdigit() else numbers[match[1]]


def repair_reserve():
    return REPAIR_TOKENS


def admission(seconds, title, shots=None):
    # Route/copy, minimum inspections, one editorial decision, a pre-build
    # plan proof, the full review and one targeted repair.
    expected = (3000 + source_count(shots) * 1700 + 4200 + reserve(seconds, title, shots or 2)
                + PLAN_PREVIEW_TOKENS + REPAIR_TOKENS)
    return max(ADMISSION_FLOOR, expected)


def inspection_key(candidate, prompt, image, model):
    return digest([4, candidate.sha256, candidate.page_url, candidate.license_url,
                   candidate.author, prompt, image, model])


def frame_key(image, question, model):
    """Exact extracted-frame SHA plus the stable visual question and model."""
    return digest(["reel-frame", 1, hashlib.sha256(str(image).encode()).hexdigest(),
                   str(question), str(model)])


def recall(key, root=INDEX):
    try:
        record = json.loads((root / (key + ".json")).read_text(encoding="utf-8"))
        body = record["body"]
        if (body["key"] == key and digest(body) == record["checksum"]
                and 0 <= time.time() - body["time"] < 7 * 86400):
            return body["result"]
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def remember(key, result, root=INDEX):
    body = dict(key=key, time=int(time.time()), result=result)
    try:
        root.mkdir(exist_ok=True, parents=True)
        path = root / (key + ".json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(body=body, checksum=digest(body)), ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        LOG.warning("REEL_INDEX_WRITE_FAILED")


def best_opening(frames, length, proposed):
    """4 fps grayscale proxy. Prefer a visible change early, close to the director's cut."""
    at = round(proposed * 4)
    last = len(frames) - round(length * 4)
    if last < 1 or not frames[0]:
        return proposed
    scores = [sum(abs(a-b) for a,b in zip(left,right))/len(left)
              for left,right in zip(frames,frames[1:])]
    def score(i):
        # Ignore abrupt flashes and require sustained change.
        window = sorted(min(30,x) for x in scores[i:i+4])
        return (window[-2] if len(window)>1 else 0) - abs(i-at)*.7
    options = range(max(0,at-4), min(last,at+4)+1)
    best = max(options, key=score, default=at)
    return best/4 if score(best)>max(3,score(at)+2) else proposed


def choose_duration(available_tokens, requested, title, shots, *, overhead=0):
    """Only shorten an unspecified duration. A zero result means no safe plan."""
    lengths = (requested,) if requested is not None else range(12, 7, -1)
    return next((n for n in lengths if 8 <= n <= 18 and
                 overhead + reserve(n, title, shots) <= available_tokens), 0)


def source_count(shots):
    return max(2, shots or 0)
