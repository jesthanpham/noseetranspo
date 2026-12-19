import io
import json
import urllib.error
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scripts import check_site_fresh as check_site

SAMPLE = Path(__file__).parent / "fixtures" / "site-sample" / "data" / "summary.json"
URL = "https://site.example"


def summary(service_date="2026-12-18") -> bytes:
    return json.dumps({"latest": {"service_date": service_date}, "meta": {}}).encode()


def at(y, m, d, h=0, minute=0, tz=UTC):
    return datetime(y, m, d, h, minute, tzinfo=tz)


def fail_message(body, now, **kw):
    with pytest.raises(check_site.SiteCheckError) as e:
        check_site.check(body, now, **kw)
    return str(e.value)


def test_the_real_export_format_is_what_the_check_reads():
    assert check_site.service_date(SAMPLE.read_bytes()).isoformat() == "2026-12-05"


def test_yesterday_is_fresh():
    assert "fresh" in check_site.check(summary("2026-12-18"), at(2026, 12, 19, 15))


def test_two_days_old_is_stale_by_default_and_the_message_says_why():
    msg = fail_message(summary("2026-12-17"), at(2026, 12, 19, 15))
    assert "stale" in msg and "2026-12-17" in msg and "2 days" in msg


def test_age_exactly_at_the_limit_passes_and_one_over_fails():
    assert "fresh" in check_site.check(summary("2026-12-17"), at(2026, 12, 19, 15), max_age_days=2)
    fail_message(summary("2026-12-16"), at(2026, 12, 19, 15), max_age_days=2)


def test_today_is_judged_in_toronto_not_utc():
    toronto = check_site.TZ
    # 23:30 Toronto on the 18th is 04:30 UTC on the 19th: still the 18th in Toronto, so 12-17 is age 1.
    assert "fresh" in check_site.check(summary("2026-12-17"), at(2026, 12, 18, 23, 30, toronto))
    assert at(2026, 12, 18, 23, 30, toronto).astimezone(UTC).day == 19
    # 00:30 Toronto on the 19th is the 19th: 12-17 is now age 2.
    fail_message(summary("2026-12-17"), at(2026, 12, 19, 0, 30, toronto))


@pytest.mark.parametrize("day", ["2026-03-08", "2026-03-09", "2026-11-01", "2026-11-02"])
def test_the_check_time_is_the_same_toronto_date_across_clock_changes(day):
    # Spring forward is 2026-03-08 and fall back 2026-11-01. 14:43 UTC is 09:43 or 10:43 Toronto.
    now = datetime.fromisoformat(f"{day}T14:43:00+00:00")
    assert now.astimezone(check_site.TZ).date().isoformat() == day
    previous = (now.date() - timedelta(days=1)).isoformat()
    assert "fresh" in check_site.check(summary(previous), now)
    fail_message(summary((now.date() - timedelta(days=2)).isoformat()), now)


@pytest.mark.parametrize(
    "instant, toronto_date",
    [
        ("2026-03-08T04:59:00+00:00", "2026-03-07"),  # 23:59 EST, an hour before the clocks change
        ("2026-03-08T05:01:00+00:00", "2026-03-08"),
        ("2026-11-01T03:59:00+00:00", "2026-10-31"),  # 23:59 EDT
        ("2026-11-01T04:01:00+00:00", "2026-11-01"),
    ],
)
def test_the_toronto_date_rolls_over_at_local_midnight_on_clock_change_days(instant, toronto_date):
    now = datetime.fromisoformat(instant)
    newest = date.fromisoformat(toronto_date) - timedelta(days=1)
    assert f"({toronto_date}, Toronto)" in check_site.check(summary(newest.isoformat()), now)


def test_a_service_date_in_the_future_fails():
    assert "future" in fail_message(summary("2026-12-25"), at(2026, 12, 19, 15))


def test_today_is_not_in_the_future():
    assert "fresh" in check_site.check(summary("2026-12-19"), at(2026, 12, 19, 15))


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html>Not found</html>",
        b"\xff\xfe",
        b"[]",
        b"null",
        b'{"meta": {}}',
        b'{"latest": null}',
        b'{"latest": []}',
        b'{"latest": {}}',
        b'{"latest": {"service_date": null}}',
        b'{"latest": {"service_date": 20261218}}',
        b'{"latest": {"service_date": "yesterday"}}',
        b'{"latest": {"service_date": "2026-13-45"}}',
        b'{"latest": {"service_date": "2026-12-18T00:00:00"}}',
    ],
)
def test_a_malformed_file_fails_with_a_message(body):
    msg = fail_message(body, at(2026, 12, 19, 15))
    assert "summary.json" in msg


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_of(*outcomes):
    calls = []

    def opener(request, timeout):
        calls.append((request.full_url, timeout, request.get_header("User-agent")))
        outcome = outcomes[min(len(calls), len(outcomes)) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return Response(outcome)

    opener.calls = calls
    return opener


def http_error(code):
    return urllib.error.HTTPError(URL, code, "x", {}, None)


def test_fetch_returns_the_body_with_a_user_agent_and_timeout():
    opener = opener_of(b"{}")
    assert check_site.fetch(URL, opener, sleep=lambda s: None) == b"{}"
    assert opener.calls == [(URL, check_site.TIMEOUT_SECONDS, "site-freshness-check")]


def test_a_network_error_is_retried_then_reported():
    opener = opener_of(urllib.error.URLError("name not resolved"))
    sleeps = []
    with pytest.raises(check_site.SiteCheckError) as e:
        check_site.fetch(URL, opener, sleep=sleeps.append)
    assert len(opener.calls) == check_site.ATTEMPTS and len(sleeps) == check_site.ATTEMPTS - 1
    assert "name not resolved" in str(e.value) and URL in str(e.value)


def test_a_timeout_is_a_network_error():
    with pytest.raises(check_site.SiteCheckError, match="TimeoutError"):
        check_site.fetch(URL, opener_of(TimeoutError("timed out")), sleep=lambda s: None)


def test_a_transient_failure_followed_by_success_passes():
    opener = opener_of(http_error(503), b"{}")
    assert check_site.fetch(URL, opener, sleep=lambda s: None) == b"{}"


def test_a_missing_file_is_final_and_not_retried():
    opener = opener_of(http_error(404))
    with pytest.raises(check_site.SiteCheckError, match="HTTP 404"):
        check_site.fetch(URL, opener, sleep=lambda s: None)
    assert len(opener.calls) == 1


def test_main_exit_codes_and_messages(monkeypatch, capsys):
    now = at(2026, 12, 19, 15)
    monkeypatch.setattr(check_site, "fetch", lambda url: summary("2026-12-18"))
    assert check_site.main([URL + "/"], now=now) == 0
    assert "fresh" in capsys.readouterr().out

    monkeypatch.setattr(check_site, "fetch", lambda url: summary("2026-12-01"))
    assert check_site.main([URL], now=now) == 1
    assert capsys.readouterr().err.startswith("SITE CHECK FAILED: site is stale")

    def down(url):
        raise check_site.SiteCheckError("could not fetch: HTTP 404")

    monkeypatch.setattr(check_site, "fetch", down)
    assert check_site.main([URL], now=now) == 1


def test_main_requests_the_summary_path(monkeypatch):
    seen = []
    monkeypatch.setattr(check_site, "fetch", lambda url: seen.append(url) or summary("2026-12-18"))
    check_site.main([URL + "/"], now=at(2026, 12, 19, 15))
    assert seen == [URL + "/data/summary.json"]
