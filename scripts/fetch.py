"""Build docs/lotto_v1.json, the Lotto 6/45 draw history for the 토요일 로또 app.

Sources, in order:
  1. dhlottery JSON (all rounds) — the official result page's own data call.
  2. smok95 GitHub Pages mirror (all.json) — only when the primary fails.

When the primary answers, its latest round is cross-checked against the
mirror (latest.json, or the per-round file when the two are on different
rounds). Any failure (both sources down, validation error, cross-check
mismatch, round going backwards) leaves the previous output file untouched
and exits 1, so the workflow's Telegram notice reports the failure.

The output is rewritten only when the draws change, so ``updated_at`` means
"last content change", not "last check". Standard library only.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

KST = timezone(timedelta(hours=9))
SCHEMA = 1
FIELDS = ["round", "date", "numbers", "bonus", "winners", "amounts"]
RANKS = 5
FIRST_DRAW = datetime(2002, 12, 7, 21, 0, tzinfo=KST)  # round 1, results out by 21:00

PRIMARY_URL = "https://www.dhlottery.co.kr/lt645/selectPstLt645Info.do?srchLtEpsd=all"
PRIMARY_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.dhlottery.co.kr/lt645/result",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}
MIRROR_BASE = "https://smok95.github.io/lotto/results"
MIRROR_ALL_URL = f"{MIRROR_BASE}/all.json"
MIRROR_LATEST_URL = f"{MIRROR_BASE}/latest.json"
MIRROR_HEADERS = {"User-Agent": "lotto-results-bot", "Accept": "application/json"}

Draw = list  # [round, "YYYY-MM-DD", [n1..n6], bonus, [w1..w5], [a1..a5]]
Transport = Callable[[str, dict], str]


class SourceError(Exception):
    """A source did not answer, or answered with something unparseable."""


class ValidationError(Exception):
    """The data parsed but breaks a validation rule."""


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

def http_get(url: str, headers: dict, timeout: float = 30.0) -> str:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        final_url = response.geturl()
        if "error" in final_url.lower() and final_url != url:
            raise SourceError(f"redirected to {final_url}")
        # errors="replace": a block page in another encoding (EUC-KR) then
        # fails JSON parsing as a SourceError instead of crashing.
        return response.read().decode("utf-8", errors="replace")


NETWORK_ERRORS = (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError)


def fetch_text(transport: Transport, url: str, headers: dict, attempts: int = 2,
               pause: float = 5.0, sleep: Callable[[float], None] = time.sleep) -> str:
    last: Exception | None = None
    for attempt in range(attempts):
        if attempt:
            sleep(pause)
        try:
            return transport(url, headers)
        except SourceError as error:
            last = error
        except NETWORK_ERRORS as error:
            last = error
    raise SourceError(f"{type(last).__name__}: {last}")


# --------------------------------------------------------------------------
# Mapping
# --------------------------------------------------------------------------

def _int(value) -> int:
    if isinstance(value, bool):
        raise SourceError(f"not an integer: {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    raise SourceError(f"not an integer: {value!r}")


def _iso_date(text: str, fmt: str) -> str:
    try:
        return datetime.strptime(text, fmt).date().isoformat()
    except (TypeError, ValueError) as error:
        raise SourceError(f"bad date {text!r}") from error


def _loads(text: str):
    try:
        return json.loads(text)
    except (TypeError, ValueError) as error:
        snippet = (text or "")[:60].replace("\n", " ")
        raise SourceError(f"not JSON: {snippet!r}") from error


def map_primary_item(item: dict) -> Draw:
    try:
        return [
            _int(item["ltEpsd"]),
            _iso_date(item["ltRflYmd"], "%Y%m%d"),
            sorted(_int(item[f"tm{i}WnNo"]) for i in range(1, 7)),
            _int(item["bnsWnNo"]),
            [_int(item[f"rnk{i}WnNope"]) for i in range(1, RANKS + 1)],
            [_int(item[f"rnk{i}WnAmt"]) for i in range(1, RANKS + 1)],
        ]
    except (KeyError, TypeError) as error:
        raise SourceError(f"primary item missing field: {error}") from error


def map_mirror_item(item: dict) -> Draw:
    try:
        divisions = item["divisions"]
        if not isinstance(divisions, list) or len(divisions) != RANKS:
            raise SourceError(f"mirror divisions: {divisions!r}")
        # The mirror writes {} for a rank nobody won (e.g. round 1, rank 1).
        return [
            _int(item["draw_no"]),
            _iso_date(str(item["date"])[:10], "%Y-%m-%d"),
            sorted(_int(n) for n in item["numbers"]),
            _int(item["bonus_no"]),
            [_int(d.get("winners", 0)) for d in divisions],
            [_int(d.get("prize", 0)) for d in divisions],
        ]
    except (KeyError, TypeError, AttributeError) as error:
        raise SourceError(f"mirror item missing field: {error}") from error


def parse_primary(text: str) -> list[Draw]:
    data = _loads(text)
    try:
        items = data["data"]["list"]
    except (KeyError, TypeError) as error:
        raise SourceError("primary: no data.list") from error
    if not isinstance(items, list) or not items:
        raise SourceError("primary: empty data.list")
    return sorted((map_primary_item(i) for i in items), key=lambda d: d[0])


def parse_mirror_all(text: str) -> list[Draw]:
    items = _loads(text)
    if not isinstance(items, list) or not items:
        raise SourceError("mirror: all.json is not a non-empty list")
    return sorted((map_mirror_item(i) for i in items), key=lambda d: d[0])


def parse_mirror_one(text: str) -> Draw:
    item = _loads(text)
    if not isinstance(item, dict):
        raise SourceError("mirror: round file is not an object")
    return map_mirror_item(item)


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------

def _check_draw(draw: Draw) -> None:
    rnd, _, numbers, bonus, winners, amounts = draw
    if len(numbers) != 6:
        raise ValidationError(f"round {rnd}: {len(numbers)} numbers, expected 6")
    if any(not 1 <= n <= 45 for n in numbers):
        raise ValidationError(f"round {rnd}: number out of 1..45 in {numbers}")
    if len(set(numbers)) != 6:
        raise ValidationError(f"round {rnd}: duplicate numbers {numbers}")
    if not 1 <= bonus <= 45:
        raise ValidationError(f"round {rnd}: bonus {bonus} out of 1..45")
    if bonus in numbers:
        raise ValidationError(f"round {rnd}: bonus {bonus} is among the numbers")
    if len(winners) != RANKS or len(amounts) != RANKS:
        raise ValidationError(f"round {rnd}: expected {RANKS} ranks")
    if any(v < 0 for v in winners + amounts):
        raise ValidationError(f"round {rnd}: negative winners/amount")


def validate(draws: list[Draw], now: datetime) -> None:
    if not draws:
        raise ValidationError("no draws")
    for draw in draws:
        _check_draw(draw)
    rounds = [d[0] for d in draws]
    if rounds != list(range(1, len(draws) + 1)):
        gap = next((i + 1 for i, r in enumerate(rounds) if r != i + 1), None)
        raise ValidationError(f"rounds are not contiguous from 1 (first break at round {gap})")
    dates = [d[1] for d in draws]
    if any(b <= a for a, b in zip(dates, dates[1:])):
        raise ValidationError("draw dates do not increase")
    latest = date.fromisoformat(dates[-1])
    if latest.weekday() != 5:
        raise ValidationError(f"latest round {rounds[-1]} date {latest} is not a Saturday")
    if latest > now.astimezone(KST).date():
        raise ValidationError(f"latest round {rounds[-1]} date {latest} is in the future")


def core(draw: Draw) -> list:
    """Round, date, numbers, bonus — what must match between sources."""
    return draw[:4]


def expected_round(now: datetime) -> int:
    """Round whose results should be out by `now` (draws every Saturday)."""
    if now < FIRST_DRAW:
        return 0
    return (now - FIRST_DRAW).days // 7 + 1


# --------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------

def cross_check(draws: list[Draw], transport: Transport, fetch: Callable) -> str:
    """Compare the primary's data with the mirror. Raises ValidationError on mismatch."""
    by_round = {d[0]: d for d in draws}
    latest = draws[-1][0]
    try:
        mirror = parse_mirror_one(fetch(transport, MIRROR_LATEST_URL, MIRROR_HEADERS))
        if mirror[0] > latest:
            ahead = mirror[0]
            mirror = parse_mirror_one(
                fetch(transport, f"{MIRROR_BASE}/{latest}.json", MIRROR_HEADERS))
            label = f"mirror ahead ({ahead}), round {latest} matches"
        elif mirror[0] < latest:
            label = f"mirror lags ({mirror[0]}), round {mirror[0]} matches"
        else:
            label = f"match (round {latest})"
    except SourceError as error:
        return f"mirror unavailable ({error})"
    ours = by_round.get(mirror[0])
    if ours is None or core(ours) != core(mirror):
        raise ValidationError(
            f"cross-check mismatch on round {mirror[0]}: "
            f"primary {core(ours) if ours else None} vs mirror {core(mirror)}")
    return label


def build(transport: Transport, now: datetime, fetch: Callable, log: Callable) -> tuple:
    """Return (draws, source, crosscheck). Raises SourceError/ValidationError."""
    try:
        draws = parse_primary(fetch(transport, PRIMARY_URL, PRIMARY_HEADERS))
        validate(draws, now)
    except (SourceError, ValidationError) as error:
        log(f"primary failed: {error}; trying the mirror")
        draws = parse_mirror_all(fetch(transport, MIRROR_ALL_URL, MIRROR_HEADERS))
        validate(draws, now)
        return draws, "smok95", f"primary failed ({error})"
    return draws, "dhlottery", cross_check(draws, transport, fetch)


def make_doc(draws: list[Draw], source: str, now: datetime) -> dict:
    return {
        "schema": SCHEMA,
        "updated_at": now.astimezone(KST).isoformat(timespec="seconds"),
        "latest_round": draws[-1][0],
        "latest_date": draws[-1][1],
        "source": source,
        "fields": FIELDS,
        "draws": draws,
    }


def dumps(doc: dict) -> str:
    """Compact JSON with one draw per line (small, and weekly diffs are one line)."""
    head = {k: v for k, v in doc.items() if k != "draws"}
    compact = dict(separators=(",", ":"), ensure_ascii=False)
    rows = ",\n".join(json.dumps(d, **compact) for d in doc["draws"])
    return json.dumps(head, **compact)[:-1] + ',"draws":[\n' + rows + "\n]}\n"


def load_previous(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None  # unreadable previous file: just replace it
    return doc if isinstance(doc, dict) else None


def should_write(previous: dict | None, draws: list[Draw]) -> bool:
    if previous is None:
        return True
    return (previous.get("schema") != SCHEMA or previous.get("fields") != FIELDS
            or previous.get("draws") != draws)


def check_not_backwards(previous: dict | None, draws: list[Draw]) -> None:
    prev_latest = (previous or {}).get("latest_round")
    if isinstance(prev_latest, int) and draws[-1][0] < prev_latest:
        raise ValidationError(
            f"latest round would go backwards ({prev_latest} -> {draws[-1][0]})")


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".lotto_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)  # mkstemp makes 0600
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def summary(draws: list[Draw], source: str, crosscheck: str, changed: bool,
            now: datetime) -> str:
    rnd, day, numbers, bonus = core(draws[-1])
    expected = expected_round(now)
    behind = f" | behind schedule (expected {expected})" if rnd < expected else ""
    nums = " ".join(str(n) for n in numbers)
    return (f"summary: {rnd}회 {day} [{nums} + {bonus}] | source={source} | "
            f"crosscheck={crosscheck} | changed={str(changed).lower()}{behind}")


def main(argv=None, transport: Transport = http_get, now: datetime | None = None,
         sleep: Callable[[float], None] = time.sleep) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", default="docs/lotto_v1.json")
    parser.add_argument("--attempts", type=int, default=2, help="tries per request")
    parser.add_argument("--retry-pause", type=float, default=5.0)
    args = parser.parse_args(argv)
    now = now or datetime.now(KST)
    output = Path(args.output)

    def fetch(trans: Transport, url: str, headers: dict) -> str:
        return fetch_text(trans, url, headers, args.attempts, args.retry_pause, sleep)

    def log(message: str) -> None:
        print(message, flush=True)

    try:
        draws, source, crosscheck = build(transport, now, fetch, log)
        previous = load_previous(output)
        check_not_backwards(previous, draws)
    except (SourceError, ValidationError) as error:
        log(f"FAILED: {type(error).__name__}: {error}; {output} left untouched")
        return 1

    changed = should_write(previous, draws)
    if changed:
        write_atomic(output, dumps(make_doc(draws, source, now)))
        log(f"wrote {output} ({output.stat().st_size} bytes)")
    else:
        log(f"{output} unchanged")
    log(summary(draws, source, crosscheck, changed, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
