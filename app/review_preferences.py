"""Local aggregate preferences. No video paths, text, IDs, or raw selection history."""
from pathlib import Path

from app.validation import file_lock, json_read, json_write

KEY = "candidate-preferences.json"
BUCKETS = ("15–30", "30–45", "45–60", "60–90")
CAP = 1000


def empty():
    return {"reviews": 0, "chosen": [0] * 4, "offered": [0] * 4}


def load(cache: Path):
    try:
        value = json_read(cache / KEY)
        if not isinstance(value, dict) or set(value) != set(empty()):
            return empty()
        if type(value["reviews"]) is not int or not 0 <= value["reviews"] <= CAP:
            return empty()
        for key in ("chosen", "offered"):
            row = value[key]
            if not isinstance(row, list) or len(row) != 4 or any(type(x) is not int or not 0 <= x <= CAP for x in row):
                return empty()
        if any(a > b for a, b in zip(value["chosen"], value["offered"])):
            return empty()
        return value
    except (OSError, ValueError, TypeError):
        return empty()


def bucket(clip):
    duration = clip.end - clip.start
    return 0 if duration < 30 else 1 if duration < 45 else 2 if duration < 60 else 3


def hint(profile):
    if profile["reviews"] < 3:
        return None
    eligible = [i for i, count in enumerate(profile["offered"]) if count >= 3]
    if len(eligible) < 2:
        return None
    # Laplace smoothing prevents a single selection from dominating.
    rates = [(profile["chosen"][i] + 1) / (profile["offered"][i] + 2) for i in range(4)]
    best = max(eligible, key=lambda i: rates[i])
    if rates[best] - min(rates[i] for i in eligible) < 0.15:
        return None
    return BUCKETS[best]


def record(cache: Path, pool, selected, recommended):
    # An unchanged default is not evidence of an independent preference.
    if not selected or set(selected) == set(recommended):
        return False
    cache.mkdir(parents=True, exist_ok=True)
    with file_lock(cache / (KEY + ".lock")):
        profile = load(cache)
        if profile["reviews"] >= CAP or max(profile["offered"]) >= CAP - len(pool):
            profile = {"reviews": profile["reviews"] // 2,
                       "chosen": [x // 2 for x in profile["chosen"]],
                       "offered": [x // 2 for x in profile["offered"]]}
        profile["reviews"] += 1
        for i, clip in enumerate(pool):
            group = bucket(clip)
            profile["offered"][group] += 1
            if i in selected:
                profile["chosen"][group] += 1
        json_write(cache / KEY, profile)
    return True


def reset(cache: Path):
    cache.mkdir(parents=True, exist_ok=True)
    with file_lock(cache / (KEY + ".lock")):
        (cache / KEY).unlink(missing_ok=True)
