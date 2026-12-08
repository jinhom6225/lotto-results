"""Tests for scripts/fetch.py (unittest classes: run with pytest or unittest, no network)."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import fetch  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
NOW = datetime(2026, 12, 8, 18, 0, tzinfo=fetch.KST)  # day the fixtures were saved

PRIMARY_TEXT = (FIXTURES / "dhlottery_all.json").read_text(encoding="utf-8")
MIRROR_ALL_TEXT = (FIXTURES / "smok95_all.json").read_text(encoding="utf-8")
MIRROR_LATEST_TEXT = (FIXTURES / "smok95_latest.json").read_text(encoding="utf-8")
PRIMARY_DATA = json.loads(PRIMARY_TEXT)
MIRROR_ALL = json.loads(MIRROR_ALL_TEXT)

ROUND_1 = [1, "2002-12-07", [10, 23, 29, 33, 37, 40], 16,
           [0, 1, 28, 2537, 40155], [0, 143934100, 5140500, 113400, 10000]]
ROUND_1253 = [1253, "2026-12-05", [6, 12, 16, 20, 32, 41], 18,
              [16, 89, 3799, 167446, 2664568], [1681434985, 50380075, 1180265, 50000, 5000]]


def http_error(url, code=403):
    # URLError (HTTPError's base, caught the same way) avoids HTTPError's
    # unclosed-response ResourceWarning in tests.
    return urllib.error.URLError(f"HTTP {code} for {url}")


def mirror_round_text(rnd):
    return json.dumps(MIRROR_ALL[rnd - 1])


def primary_without_last(n=1):
    data = copy.deepcopy(PRIMARY_DATA)
    data["data"]["list"] = data["data"]["list"][:-n]
    return json.dumps(data)


class FakeTransport:
    """Maps URL -> text, or an exception (instance) to raise. Records calls."""

    def __init__(self, routes):
        self.routes = dict(routes)
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if url not in self.routes:
            raise http_error(url, 404)
        value = self.routes[url]
        if isinstance(value, list):  # a sequence of answers, one per call
            value = value.pop(0) if len(value) > 1 else value[0]
        if isinstance(value, BaseException):
            raise value
        return value


def routes(primary=PRIMARY_TEXT, latest=MIRROR_LATEST_TEXT, mirror_all=MIRROR_ALL_TEXT,
           **per_round):
    table = {
        fetch.PRIMARY_URL: primary,
        fetch.MIRROR_LATEST_URL: latest,
        fetch.MIRROR_ALL_URL: mirror_all,
    }
    for key, value in per_round.items():  # r1252=<text>
        table[f"{fetch.MIRROR_BASE}/{key[1:]}.json"] = value
    return {k: v for k, v in table.items() if v is not None}


def run_main(transport, output, now=NOW):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fetch.main(["--output", str(output), "--retry-pause", "0"],
                          transport=transport, now=now, sleep=lambda _s: None)
    return code, out.getvalue()


def good_draws():
    return fetch.parse_primary(PRIMARY_TEXT)


class MappingTest(unittest.TestCase):
    def test_primary_first_and_latest_rounds(self):
        draws = good_draws()
        self.assertEqual(len(draws), 1253)
        self.assertEqual(draws[0], ROUND_1)
        self.assertEqual(draws[-1], ROUND_1253)

    def test_mirror_maps_to_the_same_rows(self):
        mirror = fetch.parse_mirror_all(MIRROR_ALL_TEXT)
        self.assertEqual(mirror[0], ROUND_1)  # {} division -> 0 winners, 0 amount
        self.assertEqual(mirror, good_draws())

    def test_mirror_single_round(self):
        self.assertEqual(fetch.parse_mirror_one(MIRROR_LATEST_TEXT), ROUND_1253)

    def test_primary_sorts_by_round_and_numbers(self):
        data = copy.deepcopy(PRIMARY_DATA)
        data["data"]["list"].reverse()
        item = data["data"]["list"][0]
        item["tm1WnNo"], item["tm6WnNo"] = item["tm6WnNo"], item["tm1WnNo"]
        self.assertEqual(fetch.parse_primary(json.dumps(data)), good_draws())

    def test_numeric_strings_accepted(self):
        item = dict(PRIMARY_DATA["data"]["list"][-1], ltEpsd="1253", tm1WnNo="6")
        self.assertEqual(fetch.map_primary_item(item), ROUND_1253)

    def test_unparseable_primary_answers(self):
        bad = {
            "html (WAF page)": "<html><body>error</body></html>",
            "no data.list": json.dumps({"data": {}}),
            "empty list": json.dumps({"data": {"list": []}}),
            "missing field": json.dumps({"data": {"list": [{"ltEpsd": 1}]}}),
            "bool number": json.dumps({"data": {"list": [
                dict(PRIMARY_DATA["data"]["list"][0], tm1WnNo=True)]}}),
            "bad date": json.dumps({"data": {"list": [
                dict(PRIMARY_DATA["data"]["list"][0], ltRflYmd="2002-12-07")]}}),
        }
        for name, text in bad.items():
            with self.subTest(name), self.assertRaises(fetch.SourceError):
                fetch.parse_primary(text)

    def test_unparseable_mirror_answers(self):
        bad_item = dict(MIRROR_ALL[0], divisions=[{}])
        for text in ("[]", "{}", json.dumps([bad_item]), "not json"):
            with self.subTest(text[:20]), self.assertRaises(fetch.SourceError):
                fetch.parse_mirror_all(text)


class ValidationTest(unittest.TestCase):
    def assertInvalid(self, draws, fragment):
        with self.assertRaises(fetch.ValidationError) as ctx:
            fetch.validate(draws, NOW)
        self.assertIn(fragment, str(ctx.exception))

    def mutate_latest(self, index, value):
        draws = good_draws()
        draws[-1][index] = value
        return draws

    def test_real_data_passes(self):
        fetch.validate(good_draws(), NOW)

    def test_five_numbers(self):
        self.assertInvalid(self.mutate_latest(2, [6, 12, 16, 20, 32]), "expected 6")

    def test_number_below_range(self):
        self.assertInvalid(self.mutate_latest(2, [0, 12, 16, 20, 32, 41]), "out of 1..45")

    def test_number_above_range(self):
        self.assertInvalid(self.mutate_latest(2, [6, 12, 16, 20, 32, 46]), "out of 1..45")

    def test_duplicate_numbers(self):
        self.assertInvalid(self.mutate_latest(2, [6, 6, 16, 20, 32, 41]), "duplicate")

    def test_bonus_out_of_range(self):
        for bonus in (0, 46):
            with self.subTest(bonus):
                self.assertInvalid(self.mutate_latest(3, bonus), "bonus")

    def test_bonus_among_numbers(self):
        self.assertInvalid(self.mutate_latest(3, 41), "among the numbers")

    def test_rank_count(self):
        self.assertInvalid(self.mutate_latest(4, [1, 2, 3, 4]), "ranks")

    def test_negative_amount(self):
        self.assertInvalid(self.mutate_latest(5, [-1, 0, 0, 0, 0]), "negative")

    def test_gap_in_rounds(self):
        draws = good_draws()
        del draws[499]
        self.assertInvalid(draws, "not contiguous")

    def test_rounds_not_starting_at_1(self):
        self.assertInvalid(good_draws()[1:], "not contiguous")

    def test_empty(self):
        self.assertInvalid([], "no draws")

    def test_dates_not_increasing(self):
        draws = good_draws()
        draws[10][1] = draws[9][1]
        self.assertInvalid(draws, "do not increase")

    def test_latest_not_saturday(self):
        self.assertInvalid(self.mutate_latest(1, "2026-12-06"), "not a Saturday")

    def test_latest_in_future(self):
        draws = good_draws()
        draws.append([1254, "2026-12-12", [1, 2, 3, 4, 5, 6], 7, [0] * 5, [0] * 5])
        self.assertInvalid(draws, "in the future")

    def test_zero_amounts_allowed_for_a_fresh_round(self):
        fetch.validate(self.mutate_latest(5, [0, 0, 0, 0, 0]), NOW)


class ExpectedRoundTest(unittest.TestCase):
    def test_schedule(self):
        cases = [
            (datetime(2002, 12, 7, 20, 0, tzinfo=fetch.KST), 0),
            (datetime(2002, 12, 7, 21, 0, tzinfo=fetch.KST), 1),
            (datetime(2026, 12, 5, 20, 59, tzinfo=fetch.KST), 1252),
            (datetime(2026, 12, 5, 21, 10, tzinfo=fetch.KST), 1253),
            (NOW, 1253),
            (datetime(2026, 12, 12, 21, 10, tzinfo=fetch.KST), 1254),
        ]
        for now, expected in cases:
            with self.subTest(now):
                self.assertEqual(fetch.expected_round(now), expected)


class FakeResponse:
    def __init__(self, body: bytes, final_url: str):
        self.body, self.final_url = body, final_url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self.final_url

    def read(self):
        return self.body


class HttpGetTest(unittest.TestCase):
    def test_non_utf8_block_page_becomes_source_error(self):
        body = "<html>접근이 차단되었습니다</html>".encode("euc-kr")
        response = FakeResponse(body, fetch.PRIMARY_URL)
        with mock.patch.object(fetch.urllib.request, "urlopen", return_value=response):
            text = fetch.http_get(fetch.PRIMARY_URL, fetch.PRIMARY_HEADERS)
        with self.assertRaises(fetch.SourceError):
            fetch.parse_primary(text)

    def test_redirect_to_error_page_is_source_error(self):
        response = FakeResponse(b"<html/>", "https://www.dhlottery.co.kr/error.html")
        with mock.patch.object(fetch.urllib.request, "urlopen", return_value=response):
            with self.assertRaises(fetch.SourceError):
                fetch.http_get(fetch.PRIMARY_URL, fetch.PRIMARY_HEADERS)

    def test_sends_headers(self):
        response = FakeResponse(b"{}", fetch.PRIMARY_URL)
        with mock.patch.object(fetch.urllib.request, "urlopen",
                               return_value=response) as urlopen:
            self.assertEqual(fetch.http_get(fetch.PRIMARY_URL, fetch.PRIMARY_HEADERS), "{}")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Referer"), fetch.PRIMARY_HEADERS["Referer"])

    def test_main_falls_back_when_primary_is_a_euc_kr_page(self):
        body = "<html>차단</html>".encode("euc-kr")

        def transport(url, headers):
            if url == fetch.PRIMARY_URL:
                with mock.patch.object(fetch.urllib.request, "urlopen",
                                       return_value=FakeResponse(body, url)):
                    return fetch.http_get(url, headers)
            if url == fetch.MIRROR_ALL_URL:
                return MIRROR_ALL_TEXT
            raise urllib.error.URLError("offline")

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "lotto_v1.json"
            code, out = run_main(transport, output)
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(output.read_text())["source"], "smok95")


class FetchTextTest(unittest.TestCase):
    def test_retries_then_succeeds(self):
        transport = FakeTransport({"u": [TimeoutError("slow"), "ok"]})
        self.assertEqual(fetch.fetch_text(transport, "u", {}, 2, 0, lambda _s: None), "ok")
        self.assertEqual(len(transport.calls), 2)

    def test_gives_up_as_source_error(self):
        transport = FakeTransport({"u": http_error("u", 500)})
        with self.assertRaises(fetch.SourceError):
            fetch.fetch_text(transport, "u", {}, 2, 0, lambda _s: None)
        self.assertEqual(len(transport.calls), 2)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.output = self.dir / "docs" / "lotto_v1.json"

    def tearDown(self):
        self.tmp.cleanup()

    def doc(self):
        return json.loads(self.output.read_text(encoding="utf-8"))

    def seed_previous(self, primary_text=None):
        """Write a valid previous file (default: rounds 1..1252)."""
        transport = FakeTransport(routes(primary=primary_text or primary_without_last(),
                                         latest=mirror_round_text(1252)))
        code, _ = run_main(transport, self.output,
                           now=datetime(2026, 11, 29, 9, 10, tzinfo=fetch.KST))
        self.assertEqual(code, 0)
        return self.output.read_bytes()

    def assertPreserved(self, before):
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual([p.name for p in self.output.parent.iterdir()], ["lotto_v1.json"])

    # --- success paths -------------------------------------------------

    def test_primary_success_writes_compact_doc(self):
        transport = FakeTransport(routes())
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 0, out)
        doc = self.doc()
        self.assertEqual(doc["schema"], 1)
        self.assertEqual(doc["updated_at"], "2026-12-08T18:00:00+09:00")
        self.assertEqual(doc["latest_round"], 1253)
        self.assertEqual(doc["latest_date"], "2026-12-05")
        self.assertEqual(doc["source"], "dhlottery")
        self.assertEqual(doc["fields"], fetch.FIELDS)
        self.assertEqual(doc["draws"][0], ROUND_1)
        self.assertEqual(doc["draws"][-1], ROUND_1253)
        self.assertIn("summary: 1253회 2026-12-05 [6 12 16 20 32 41 + 18]", out)
        self.assertIn("crosscheck=match (round 1253)", out)
        self.assertIn("changed=true", out)
        self.assertLess(self.output.stat().st_size, 200_000)
        self.assertEqual(self.output.read_text().count("\n"), 1253 + 2)  # head line + one draw per line + "]}"

    def test_primary_request_sends_browser_headers(self):
        transport = FakeTransport(routes())
        run_main(transport, self.output)
        url, headers = transport.calls[0]
        self.assertEqual(url, fetch.PRIMARY_URL)
        self.assertIn("Mozilla/5.0", headers["User-Agent"])
        self.assertEqual(headers["Referer"], "https://www.dhlottery.co.kr/lt645/result")

    def test_unchanged_draws_do_not_rewrite(self):
        run_main(FakeTransport(routes()), self.output)
        before = self.output.read_bytes()
        later = datetime(2026, 12, 9, 9, 10, tzinfo=fetch.KST)
        code, out = run_main(FakeTransport(routes()), self.output, now=later)
        self.assertEqual(code, 0)
        self.assertIn("changed=false", out)
        self.assertEqual(self.output.read_bytes(), before)  # updated_at kept

    def test_new_round_rewrites(self):
        self.seed_previous()
        self.assertEqual(self.doc()["latest_round"], 1252)
        code, out = run_main(FakeTransport(routes()), self.output)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["latest_round"], 1253)
        self.assertIn("changed=true", out)

    def test_corrupt_previous_is_replaced(self):
        self.output.parent.mkdir(parents=True)
        self.output.write_text("{broken", encoding="utf-8")
        code, _ = run_main(FakeTransport(routes()), self.output)
        self.assertEqual(code, 0)
        self.assertEqual(self.doc()["latest_round"], 1253)

    def test_behind_schedule_is_reported_not_failed(self):
        transport = FakeTransport(routes())
        code, out = run_main(transport, self.output,
                             now=datetime(2026, 12, 12, 21, 10, tzinfo=fetch.KST))
        self.assertEqual(code, 0)
        self.assertIn("behind schedule (expected 1254)", out)

    # --- fallback ------------------------------------------------------

    def test_fallback_when_primary_http_fails(self):
        transport = FakeTransport(routes(primary=http_error(fetch.PRIMARY_URL)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["source"], "smok95")
        self.assertEqual(self.doc()["draws"], good_draws())
        self.assertIn("primary failed", out)
        primary_calls = [u for u, _ in transport.calls if u == fetch.PRIMARY_URL]
        self.assertEqual(len(primary_calls), 2)  # retried once

    def test_fallback_when_primary_returns_html(self):
        transport = FakeTransport(routes(primary="<html>blocked</html>"))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["source"], "smok95")

    def test_fallback_when_primary_fails_validation(self):
        data = copy.deepcopy(PRIMARY_DATA)
        data["data"]["list"][-1]["bnsWnNo"] = 41  # bonus among numbers
        transport = FakeTransport(routes(primary=json.dumps(data)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.doc()["source"], "smok95")
        self.assertIn("among the numbers", out)

    # --- cross-check ---------------------------------------------------

    def test_crosscheck_mismatch_fails_and_preserves(self):
        before = self.seed_previous()
        bad = json.loads(MIRROR_LATEST_TEXT)
        bad["bonus_no"] = 19
        code, out = run_main(FakeTransport(routes(latest=json.dumps(bad))), self.output)
        self.assertEqual(code, 1)
        self.assertIn("cross-check mismatch on round 1253", out)
        self.assertPreserved(before)

    def test_mirror_lag_compares_the_overlapping_round(self):
        transport = FakeTransport(routes(latest=mirror_round_text(1252)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 0, out)
        self.assertIn("crosscheck=mirror lags (1252), round 1252 matches", out)

    def test_mirror_lag_with_wrong_overlap_fails(self):
        bad = json.loads(mirror_round_text(1252))
        bad["numbers"] = [1, 2, 3, 4, 5, 6]
        code, out = run_main(FakeTransport(routes(latest=json.dumps(bad))), self.output)
        self.assertEqual(code, 1)
        self.assertFalse(self.output.exists())

    def test_mirror_ahead_compares_primary_latest(self):
        ahead = json.loads(MIRROR_LATEST_TEXT)
        ahead.update(draw_no=1254, date="2026-12-12T00:00:00Z")
        transport = FakeTransport(routes(primary=primary_without_last(),
                                         latest=json.dumps(ahead),
                                         r1252=mirror_round_text(1252)))
        code, out = run_main(transport, self.output,
                             now=datetime(2026, 12, 12, 21, 10, tzinfo=fetch.KST))
        self.assertEqual(code, 0, out)
        self.assertIn("mirror ahead (1254), round 1252 matches", out)
        self.assertEqual(self.doc()["latest_round"], 1252)

    def test_mirror_unavailable_still_publishes_primary(self):
        transport = FakeTransport(routes(latest=http_error(fetch.MIRROR_LATEST_URL, 503)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 0, out)
        self.assertIn("crosscheck=mirror unavailable", out)
        self.assertEqual(self.doc()["source"], "dhlottery")

    # --- failures keep the previous file -------------------------------

    def test_both_sources_down_preserves_previous(self):
        before = self.seed_previous()
        transport = FakeTransport(routes(primary=http_error(fetch.PRIMARY_URL),
                                         mirror_all=http_error(fetch.MIRROR_ALL_URL, 404)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 1)
        self.assertIn("left untouched", out)
        self.assertPreserved(before)

    def test_mirror_invalid_after_primary_failure_preserves_previous(self):
        before = self.seed_previous()
        broken = copy.deepcopy(MIRROR_ALL)
        del broken[100]
        transport = FakeTransport(routes(primary="<html/>", mirror_all=json.dumps(broken)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 1)
        self.assertIn("not contiguous", out)
        self.assertPreserved(before)

    def test_round_going_backwards_fails_and_preserves(self):
        run_main(FakeTransport(routes()), self.output)  # previous has 1253
        before = self.output.read_bytes()
        transport = FakeTransport(routes(primary=primary_without_last(),
                                         latest=mirror_round_text(1252)))
        code, out = run_main(transport, self.output)
        self.assertEqual(code, 1)
        self.assertIn("go backwards (1253 -> 1252)", out)
        self.assertPreserved(before)

    def test_failure_without_previous_writes_nothing(self):
        transport = FakeTransport(routes(primary=http_error(fetch.PRIMARY_URL),
                                         mirror_all="nope"))
        code, _ = run_main(transport, self.output)
        self.assertEqual(code, 1)
        self.assertFalse(self.output.exists())


class WriteAtomicTest(unittest.TestCase):
    def test_temp_file_removed_when_write_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.json"
            path.write_text("old", encoding="utf-8")
            original = fetch.os.replace

            def boom(_src, _dst):
                raise OSError("disk full")

            fetch.os.replace = boom
            try:
                with self.assertRaises(OSError):
                    fetch.write_atomic(path, "new")
            finally:
                fetch.os.replace = original
            self.assertEqual(path.read_text(encoding="utf-8"), "old")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["out.json"])


if __name__ == "__main__":
    unittest.main()
