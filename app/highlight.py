import json
import logging
import re
from collections import Counter
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.cancel import check
from app.config import Highlights, Settings
from app.hardware import Hardware, ollama_profile
from app.local_llm import Ollama, OllamaError
from app.validation import Highlight, Transcript

LOGGER = logging.getLogger(__name__)
CRITERIA = (
    "hook", "standalone", "completeness", "information", "interest", "context", "conciseness",
)
WEIGHTS = (13, 19, 18, 18, 9, 18, 5)
TERMINAL = re.compile(r"""[.!?。？！]['"”’」』)]*$""")
KOREAN_ENDING = re.compile(r"(니다|세요|해요|했다|한다|된다|이다|예요|이에요|네요|군요|죠)$")
CONTINUATION = re.compile(r"(는데요|은데요|인데요|고요|또는|혹은|다면|시면|으면|라면|려면|하셔서|해서|때문에)$")
ELLIPSIS = re.compile(r"""(?:…|\.{2,})['"”’」』)]*$""")
WEAK_START = re.compile(r"^(그리고|그래서|그런데|근데|하지만|그러니까|그러면|이것은|아까|방금|그것은|또한)\b")
PRIOR_CONTEXT = re.compile(r"^(아까|방금|앞서|앞에서|지난 영상|이전 영상|아니면은?|(?:보통은\s+)?여기(?:에서|서))(?:\s|$)")
INTRO = re.compile(r"^(안녕하십니까|안녕하세요|반갑습니다|구독과 좋아요|오늘 영상에서는)")
INTRO_NAME = re.compile(r"^(?:저는\s+)?[가-힣]{2,5}(?:입니다|라고 합니다)[.!]?$")
HOOK = re.compile(r"[?？]|이유|방법|핵심|차이|문제|예를 들|중요|사실|왜|어떻게")
TAKEAWAY = re.compile(r"정리하면|결국|따라서|핵심은|결론|마지막으로|확인할 수|(?:하면|할수록).{2,24}(?:됩니다|있습니다)")
TOKENS = re.compile(r"(?u)[^\W_]{2,}")
STOP = {"그리고", "하지만", "그래서", "그런데", "있는", "하는", "것이", "있습니다", "합니다", "입니다",
        "대한", "때문에", "있도록", "정말", "이렇게", "이것은", "그것은", "합니다만", "에서",
        "그러면", "하시면", "주시면", "됩니다", "이제", "제가", "여기에서", "있으시면", "해주시면"}


@dataclass(frozen=True)
class Unit:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Option:
    first: int
    last: int
    start: float
    end: float
    score: float

    @property
    def id(self):
        return f"{self.first}-{self.last}"


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    scores: list[int] = Field(min_length=7, max_length=7)
    title_unit: int
    summary_units: list[int] = Field(min_length=1, max_length=3)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picks: list[Selection] = Field(max_length=5)


def closed_sentence(text: str) -> bool:
    stem = text.rstrip("""\t .!?。？！'"”’」』)""")
    if not stem or ELLIPSIS.search(text) or CONTINUATION.search(stem):
        return False
    return bool(TERMINAL.search(text) or KOREAN_ENDING.search(stem))


def speech_units(transcript: Transcript) -> list[Unit]:
    fragments = []
    for segment in sorted(transcript.segments, key=lambda line: line.start):
        words = segment.words
        if not words or " ".join("".join(w.text for w in words).split()) != " ".join(segment.text.split()):
            fragments.append(Unit(segment.start, segment.end, segment.text))
            continue
        first = 0
        for index, word in enumerate(words):
            if index == len(words) - 1 or closed_sentence(word.text.strip()):
                text = "".join(item.text for item in words[first:index + 1]).strip()
                fragments.append(Unit(words[first].start, word.end, text))
                first = index + 1
    units: list[Unit] = []
    for part in fragments:
        if (units and not closed_sentence(units[-1].text) and part.start - units[-1].end <= 1.5
                and part.end - units[-1].start <= 35):
            previous = units.pop()
            units.append(Unit(previous.start, max(previous.end, part.end), f"{previous.text} {part.text}"))
        else:
            units.append(part)
    return units


def windows(units: list[Unit], max_seconds: float):
    """Cover the transcript with overlaps large enough for candidates spanning a window edge."""
    start = 0
    while start < len(units):
        end = start
        size = 0
        while end < len(units) and end - start < 50:
            unit = units[end]
            if end > start and (unit.end - units[start].start > 140 or size + len(unit.text) > 3500):
                break
            size += len(unit.text)
            end += 1
        yield start, end
        if end == len(units):
            return
        overlap = units[end - 1].end - max_seconds
        start = next((idx for idx in range(start + 1, end) if units[idx].start >= overlap), end)


def boundary(units: list[Unit], index: int) -> bool:
    unit = units[index]
    if not closed_sentence(unit.text):
        return False
    if index == len(units) - 1:
        return True
    return units[index + 1].start - unit.end >= -0.025


def options_for(units: list[Unit], start: int, end: int, limits: Highlights) -> list[Option]:
    target = (limits.preferred_min + limits.preferred_max) / 2
    options = []
    for first in range(start, end):
        if first and not boundary(units, first - 1) and units[first].start - units[first - 1].end <= 6:
            continue
        first_unit = units[first]
        if PRIOR_CONTEXT.search(first_unit.text):
            continue
        if (first_unit.end - first_unit.start <= 3.5
                and (INTRO.search(first_unit.text)
                     or (first_unit.start < 8 and INTRO_NAME.fullmatch(first_unit.text)))):
            continue
        for last in range(first, end):
            final = units[last]
            duration = final.end - first_unit.start
            if duration > limits.max_seconds:
                break
            if last > first and final.start - units[last - 1].end > 6:
                break
            if duration < limits.min_seconds or not boundary(units, last):
                continue
            text = " ".join(unit.text for unit in units[first:last + 1])
            words = TOKENS.findall(text)
            if len(set(words)) < 6:
                continue
            voiced = sum(unit.end - unit.start for unit in units[first:last + 1])
            if voiced / duration < 0.45:
                continue
            preferred = limits.preferred_min <= duration <= limits.preferred_max
            score = 42 + min(14, len(set(words)) / 2) + min(8, 3 * voiced / duration)
            score += (12 if preferred else 0) - abs(duration - target) / 6
            score += 10 if HOOK.search(first_unit.text[:32]) else 0
            score += 6 if TAKEAWAY.search(final.text) else 0
            score -= 7 if final.text.rstrip().endswith(("?", "？")) else 0
            if last > first:
                sentence_keys = [tuple(TOKENS.findall(unit.text.casefold())) for unit in units[first:last + 1]]
                score -= min(12, 5 * (len(sentence_keys) - len(set(sentence_keys))))
            score -= 9 if WEAK_START.search(first_unit.text) else 0
            score -= 17 if INTRO.search(first_unit.text) else 0
            options.append(Option(first, last, first_unit.start, final.end, max(0, min(100, score))))
    return options


def shortlist(options: list[Option]) -> list[Option]:
    offered = []
    starts = Counter()
    for option in sorted(options, key=lambda option: (-option.score, option.start)):
        if starts[option.first] >= 2:
            continue
        if any(abs(option.start - old.start) <= 2 and abs(option.end - old.end) <= 3 for old in offered):
            continue
        offered.append(option)
        starts[option.first] += 1
        if len(offered) == 16:
            break
    return sorted(offered, key=lambda option: (option.first, option.last))


def take_words(text: str, limit: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    prefix = clean[:limit].rsplit(" ", 1)[0]
    return (prefix if len(prefix) > limit // 2 else clean[:limit]).rstrip(",.;:") + "…"


def keywords(text: str) -> list[str]:
    words = [word for word in TOKENS.findall(text) if word.lower() not in STOP and len(word) <= 15]
    counts = Counter(words)
    return sorted(counts, key=lambda word: (-counts[word], -len(word), words.index(word)))[:5]


def result_for(units: list[Unit], option: Option, pick: Selection | None) -> Highlight:
    excerpt = units[option.first:option.last + 1]
    complete = [index for index in range(option.first, option.last + 1) if boundary(units, index)]
    title_units = [index for index in complete if not (WEAK_START.search(units[index].text)
                   or PRIOR_CONTEXT.search(units[index].text) or INTRO.search(units[index].text))]
    title_units = title_units or complete
    title_index = title_units[0]
    if pick:
        if pick.title_unit in title_units:
            title_index = pick.title_unit
        cited = {index for index in pick.summary_units if boundary(units, index)}
        summary_ids = sorted({title_index, *(cited or {option.last})})[:3]
        scores = dict(zip(CRITERIA, pick.scores))
        score = sum(weight * rating for weight, rating in zip(WEIGHTS, pick.scores)) / 10
        strengths = sorted(scores, key=scores.get, reverse=True)[:2]
        reason = "대본 평가에서 " + "·".join({
            "hook": "도입부 흥미", "standalone": "독립성", "completeness": "완결성",
            "information": "정보 전달력", "interest": "시청자 관심도",
            "context": "맥락 유지", "conciseness": "간결성",
        }[key] for key in strengths) + " 점수가 높았습니다."
    else:
        summary_ids = sorted({title_index, option.last})
        scores, score = {}, option.score
        reason = "규칙 기반으로 발화 경계, 길이, 도입부 및 발화 밀도를 평가했습니다."
    return Highlight(start=option.start, end=option.end, title=" ".join(units[title_index].text.split()),
                     summary=" ".join(take_words(units[index].text, 95) for index in summary_ids),
                     reason=reason, score=round(score, 2), scores=scores,
                     hashtags=[f"#{word}" for word in keywords(" ".join(unit.text for unit in excerpt))],
                     method="ollama" if pick else "rules")


def model_review(ollama: Ollama, model: str, units: list[Unit], start: int, end: int,
                 options: list[Option], limits: Highlights, outline: list[dict] | None = None) -> list[Highlight]:
    offered = {option.id: option for option in shortlist(options)}
    evidence = {i: units[i].text for i in range(start, end)}
    choices = [{"id": opt.id, "secs": round(opt.end - opt.start), "units": [opt.first, opt.last]}
               for opt in offered.values()]
    prompt = f"""Select 0 to {limits.max_clips} independent Korean shorts using ONLY the supplied candidate ids.
Prefer {limits.preferred_min:g} to {limits.preferred_max:g} seconds whenever the context stays coherent.
Choose clips that begin with an intelligible point, deliver a concrete explanation, and reach a conclusion.
Use the full-video outline and neighboring lines to understand the topic and identify missing context.
They are context only. The clip must contain its own setup, evidence and payoff.
Reject greetings, missing setup, unresolved pronouns that require a previous clip, and repeated explanations.
For screen instructions, use only context within the audible candidate; do not assume what a control does.
Return an empty list if no candidate meets these requirements. Do not fill a quota.
For each pick give 7 integer scores from 0 to 10 in this order:
hook in first 3 seconds, standalone, logical conclusion, informative, audience interest,
preserves context, concise. Include title_unit and 1 to 3 summary_units as integer indexes
inside that candidate. The transcript lines are indexed. Keep the speaker's meaning.
Output example: {{"picks":[{{"id":"0-2","scores":[7,8,8,7,7,9,8],"title_unit":0,"summary_units":[0,2]}}]}}
"""
    neighbors = {i: take_words(units[i].text, 95) for i in [*range(max(0, start - 2), start),
                                                          *range(end, min(len(units), end + 2))]}
    prompt += json.dumps({"candidates": choices, "transcript": evidence, "neighboring_lines": neighbors,
                          "video_outline": outline or []}, ensure_ascii=False)
    response = Review.model_validate(ollama.select(model, prompt, Review.model_json_schema()))
    results = []
    for pick in response.picks:
        opt = offered.get(pick.id)
        if (opt is None or any(not 0 <= score <= 10 for score in pick.scores)
                or any(not opt.first <= index <= opt.last for index in [pick.title_unit, *pick.summary_units])):
            continue
        results.append(result_for(units, opt, pick))
    if response.picks and not results:
        raise OllamaError("Ollama returned no valid candidate IDs or supporting transcript indexes")
    return results


def rank(candidates: list[Highlight], limits: Highlights, units: list[Unit] | None = None) -> list[Highlight]:
    picked: list[Highlight] = []
    signatures = {}
    if units:
        starts = {unit.start: index for index, unit in enumerate(units)}
        ends = {unit.end: index for index, unit in enumerate(units)}
        for clip in candidates:
            excerpt = units[starts[clip.start]:ends[clip.end] + 1]
            tokens = TOKENS.findall(" ".join(unit.text.casefold() for unit in excerpt))
            signatures[(clip.start, clip.end)] = set(zip(tokens, tokens[1:], tokens[2:]))

    def rank_key(clip):
        preferred = limits.preferred_min <= clip.end - clip.start <= limits.preferred_max
        return clip.method != "ollama", -(clip.score + 4 * preferred), clip.start

    ordered = sorted(candidates, key=rank_key)
    for item in ordered:
        if item.score < limits.min_score:
            continue
        if item.method == "ollama" and any(item.scores.get(name, 0) < 6
                                           for name in ("standalone", "completeness", "information", "context")):
            continue
        if not any(duplicates(item, old, signatures) for old in picked):
            picked.append(item)
        if len(picked) == limits.max_clips:
            break
    return picked


def duplicates(item: Highlight, old: Highlight, signatures: dict) -> bool:
    overlap = max(0, min(item.end, old.end) - max(item.start, old.start))
    if overlap / min(item.end - item.start, old.end - old.start) > 0.25:
        return True
    first = signatures.get((item.start, item.end), set())
    second = signatures.get((old.start, old.end), set())
    shared = len(first & second)
    return shared >= 6 and shared / len(first | second) >= 0.7


def discover(transcript: Transcript, settings: Settings, hardware: Hardware) -> tuple[list[Highlight], dict]:
    conf = settings.highlights
    model = ollama_profile(settings, hardware)
    active = conf.mode == "auto" and model in hardware.ollama_models
    ollama = Ollama(conf.ollama_url, conf.timeout_seconds)
    problems = []
    collected = []
    used_ai = False
    reviewed_windows, rule_windows = 0, 0
    units = speech_units(transcript)
    outline = transcript_outline(units) if active else []
    for start, end in windows(units, conf.max_seconds):
        check()
        options = options_for(units, start, end, conf)
        if not options:
            continue
        if active:
            try:
                collected.extend(model_review(ollama, model, units, start, end, options, conf, outline))
                reviewed_windows += 1
                used_ai = True
                continue
            except (OllamaError, ValidationError) as exc:
                LOGGER.warning("Local highlight review failed. Trying rules: %s", exc)
                problems.append(str(exc))
                active = False
        if conf.mode == "auto" and not problems:
            problems.append(f"Local model unavailable: {model}")
        rule_windows += 1
        collected.extend(result_for(units, option, None) for option in shortlist(options))
    return rank(collected, conf, units), {"model": model if used_ai else None, "fallback_reasons": problems,
                                    "mode": conf.mode, "local_review_ran": used_ai,
                                    "reviewed_windows": reviewed_windows, "rule_windows": rule_windows}


def transcript_outline(units: list[Unit]) -> list[dict]:
    size = max(1, (len(units) + 5) // 6)
    outline = []
    for start in range(0, len(units), size):
        section = units[start:start + size]
        opening = section[0]
        takeaway = next((item for item in reversed(section) if TAKEAWAY.search(item.text)), section[-1])
        outline.append({"time": round(opening.start), "opening": take_words(opening.text, 52),
                        "takeaway": take_words(takeaway.text, 52),
                        "topics": keywords(" ".join(item.text for item in section))[:3]})
    return outline
