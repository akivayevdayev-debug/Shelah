"""
Tests for backend/inactive_accounts.py: the two-year warn-then-delete job.

A fake Clerk + Resend behind one httpx.MockTransport and a controllable clock;
nothing reaches the network. Deletion is permanent, so most of these prove
that something is NOT deleted.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

import backend.inactive_accounts as job
import backend.routes_privacy as routes_privacy_module
from backend.logging_setup import hash_user_id

START = datetime(2029, 3, 10, 14, 0, tzinfo=timezone.utc)
EMAIL = "dormant.person@example.test"


def ms(moment):
    return int(moment.timestamp() * 1000)


def make_user(user_id, last, **over):
    user = {
        "id": user_id,
        "created_at": ms(last - timedelta(days=10)),
        "last_sign_in_at": ms(last),
        "last_active_at": ms(last),
        "banned": False,
        "locked": False,
        "private_metadata": {},
        "primary_email_address_id": "idn_1",
        "email_addresses": [{"id": "idn_1", "email_address": EMAIL,
                             "verification": {"status": "verified"}}],
    }
    user.update(over)
    return user


class World:
    def __init__(self):
        self.now = START
        self.users = {}
        self.writes = []
        self.emails = []
        self.deleted = []
        self.fail = {}  # "list" | "get" | "count" | "patch" | "email" -> status
        self.clock_skew = timedelta()
        self.total = None
        self.table_failure = False
        self.on_get = None

    def add(self, user_id="user_dormant", inactive_for=timedelta(days=800), **over):
        self.users[user_id] = make_user(user_id, self.now - inactive_for, **over)
        return self.users[user_id]

    def sign_in(self, user_id):
        self.users[user_id]["last_sign_in_at"] = ms(self.now)
        self.users[user_id]["last_active_at"] = ms(self.now)

    def warning(self, user_id="user_dormant"):
        return self.users[user_id]["private_metadata"].get("inactivity")

    def handler(self, request):
        path = request.url.path
        date = {"date": format_datetime(self.now + self.clock_skew, usegmt=True)}
        if request.url.host == "api.resend.com":
            if "email" in self.fail:
                return httpx.Response(self.fail["email"], json={"message": EMAIL})
            self.emails.append((dict(request.headers), json.loads(request.content)))
            return httpx.Response(200, json={"id": f"msg_{len(self.emails)}"})
        assert request.url.host == "api.clerk.com"
        if path == "/v1/users":
            if "list" in self.fail:
                return httpx.Response(self.fail["list"], headers={"Retry-After": "60"})
            assert request.url.params["order_by"] == "+last_active_at"
            offset, limit = int(request.url.params["offset"]), int(request.url.params["limit"])
            return httpx.Response(200, headers=date, json=list(self.users.values())[offset:offset + limit])
        if path == "/v1/users/count":
            if "count" in self.fail:
                return httpx.Response(self.fail["count"])
            return httpx.Response(200, json={"total_count": self.total or len(self.users)})
        user_id = path.split("/")[3]
        if request.method == "PATCH":
            if "patch" in self.fail:
                return httpx.Response(self.fail["patch"])
            self.writes.append(user_id)
            metadata = self.users[user_id]["private_metadata"]
            value = json.loads(request.content)["private_metadata"]["inactivity"]
            if value is None:
                metadata.pop("inactivity", None)
            else:
                metadata["inactivity"] = {**(metadata.get("inactivity") or {}), **value}
            return httpx.Response(200, json={})
        if "get" in self.fail:
            return httpx.Response(self.fail["get"])
        if self.on_get:
            self.on_get(user_id)
        if user_id not in self.users:
            return httpx.Response(404, json={})
        return httpx.Response(200, json=self.users[user_id])

    def delete_account(self, user_id):
        if self.table_failure:
            return False
        self.deleted.append(user_id)
        del self.users[user_id]
        return True

    def run(self, days=0):
        self.now += timedelta(days=days)
        return job.run_inactive_accounts(self.delete_account)


@pytest.fixture
def world(monkeypatch):
    world = World()
    monkeypatch.setenv("CLERK_SECRET_KEY", "sk_test_fake")
    monkeypatch.setenv("INACTIVE_ACCOUNT_WARNINGS_ENABLED", "true")
    monkeypatch.setenv("INACTIVE_ACCOUNT_DELETION_ENABLED", "true")
    monkeypatch.setenv("RESEND_API_KEY", "re_test_fake")
    monkeypatch.setenv("ACCOUNT_EMAIL_FROM", "Sh'elah <notices@example.test>")
    monkeypatch.delenv("INACTIVE_ACCOUNT_DELETION_LIMIT", raising=False)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.setattr(job, "_now", lambda: world.now)
    monkeypatch.setattr(
        job, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(world.handler)))
    return world


class TestTimeline:
    def test_active_account_is_untouched(self, world):
        world.add(inactive_for=timedelta(days=3))
        result = world.run()
        assert (world.writes, world.emails, world.deleted) == ([], [], [])
        assert result["scanned"] == 1 and result["inactive"] == 0 and result["stopped"] is None

    def test_a_day_short_of_two_years_is_untouched(self, world):
        two_years = START - START.replace(year=START.year - 2)
        world.add(inactive_for=two_years - timedelta(days=1))
        world.run()
        assert world.emails == []
        world.run(days=1)
        assert len(world.emails) == 1

    def test_warn_remind_delete(self, world):
        world.add()
        assert world.run()["warned"] == 1
        record = world.warning()
        assert record["message_id"] == "msg_1" and record["warned_at"] == ms(START)
        assert record["delete_after"] >= ms(START + timedelta(days=30))
        headers, body = world.emails[0]
        assert body["to"] == [EMAIL] and "10 April 2029" in body["subject"]
        assert "Download my data" in body["text"] and "sign in" in body["text"].lower()
        assert "https://shelah.org" in body["html"] and headers["idempotency-key"]

        assert world.run(days=22)["reminded"] == 0 and len(world.emails) == 1
        assert world.run(days=2)["reminded"] == 1
        assert world.emails[1][1]["subject"].startswith("Reminder")
        assert world.emails[1][0]["idempotency-key"] != headers["idempotency-key"]
        world.run(days=1)
        assert len(world.emails) == 2
        world.run(days=5)  # day 30: the date named has not arrived
        assert world.deleted == []
        assert world.run(days=1)["deleted"] == 1
        assert world.deleted == ["user_dormant"]

    def test_signing_in_on_day_29_keeps_the_account_and_clears_the_warning(self, world):
        world.add()
        world.run()
        world.now += timedelta(days=29)
        world.sign_in("user_dormant")
        assert world.run()["cancelled"] == 1
        assert world.warning() is None
        world.run(days=10)
        assert world.deleted == []

    def test_signing_in_between_listing_and_deletion_keeps_the_account(self, world):
        world.add()
        world.run()
        world.on_get = world.sign_in
        result = world.run(days=31)
        assert world.deleted == [] and result["delete_due"] == 1 and result["cancelled"] == 1
        assert world.warning() is None

    @pytest.mark.parametrize("field", ["last_sign_in_at", "last_active_at", "created_at"])
    def test_any_later_activity_field_cancels(self, world, field):
        world.add()
        world.run()
        world.now += timedelta(days=31)
        world.users["user_dormant"][field] = ms(world.now - timedelta(days=1))
        world.run()
        assert world.deleted == []

    def test_running_twice_in_a_day_sends_one_email(self, world):
        world.add()
        world.run()
        world.run()
        assert len(world.emails) == 1

    def test_retry_after_a_lost_record_reuses_the_idempotency_key(self, world):
        world.add()
        real = job._Run.record

        def fail_on_save(run, user_id, value):
            if value:
                raise job._Stop("clerk_patch_500")
            real(run, user_id, value)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(job._Run, "record", fail_on_save)
            world.run()
        world.now += timedelta(hours=1)
        world.run()
        first, second = world.emails
        assert first[0]["idempotency-key"] == second[0]["idempotency-key"]
        assert first[1] == second[1]


class TestNeverDeletes:
    def _warned(self, world, **over):
        world.add(**over)
        world.run()
        world.now += timedelta(days=31)

    def test_email_provider_failure_means_no_record_and_no_deletion(self, world, caplog):
        world.add()
        world.fail["email"] = 500
        for _ in range(3):
            result = world.run(days=31)
        assert result["email_failed"] == 1
        assert world.warning() is None and world.deleted == []
        assert EMAIL not in caplog.text and "user_dormant" not in caplog.text
        assert hash_user_id("user_dormant") in caplog.text

    @pytest.mark.parametrize("name", ["RESEND_API_KEY", "ACCOUNT_EMAIL_FROM"])
    def test_unconfigured_email(self, world, monkeypatch, name):
        monkeypatch.delenv(name)
        world.add()
        result = world.run()
        assert result["email_configured"] is False
        assert world.run(days=40)["deleted"] == 0
        assert (world.writes, world.emails) == ([], [])

    @pytest.mark.parametrize("over", [
        {"email_addresses": []},
        {"primary_email_address_id": None},
        {"email_addresses": [{"id": "idn_1", "email_address": EMAIL,
                              "verification": {"status": "unverified"}}]},
    ])
    def test_no_verified_primary_email(self, world, over):
        world.add(**over)
        assert world.run()["no_email"] == 1
        assert (world.writes, world.emails) == ([], [])

    @pytest.mark.parametrize("field", ["last_sign_in_at", "last_active_at", "created_at"])
    @pytest.mark.parametrize("value", [None, "2020-05-05", 1_600_000_000, -1, True, 9e12])
    def test_doubtful_timestamps_are_skipped(self, world, field, value):
        self._warned(world)
        world.users["user_dormant"][field] = value
        result = world.run()
        assert result["skipped"] == 1 and world.deleted == [] and len(world.emails) == 1

    @pytest.mark.parametrize("over", [{"banned": True}, {"locked": True}, {"banned": None}])
    def test_banned_locked_or_unknown(self, world, over):
        self._warned(world)
        world.users["user_dormant"].update(over)
        assert world.run()["protected"] == 1
        assert world.deleted == []

    def test_admin(self, world, monkeypatch):
        self._warned(world)
        monkeypatch.setenv("ADMIN_USER_IDS", "user_dormant")
        world.run()
        assert world.deleted == []

    @pytest.mark.parametrize("record", [
        "warned", {}, {"warned_at": 5}, {"warned_at": ms(START), "delete_after": ms(START), "message_id": "m"},
        {"delete_after": ms(START), "message_id": "m"},
        {"warned_at": ms(START - timedelta(days=60)), "delete_after": ms(START - timedelta(days=30))},
        # Recorded while the account was not yet two years inactive.
        {"warned_at": ms(START - timedelta(days=400)), "delete_after": ms(START - timedelta(days=370)),
         "message_id": "m"},
    ])
    def test_malformed_or_impossible_warning(self, world, record):
        world.add(private_metadata={"inactivity": record})
        world.run()
        assert world.deleted == []

    @pytest.mark.parametrize("fail", [("list", 429), ("list", 500), ("count", 500), ("get", 500), ("get", 429)])
    def test_clerk_faults(self, world, fail):
        self._warned(world)
        world.fail[fail[0]] = fail[1]
        result = world.run()
        assert result["stopped"] and world.deleted == []

    def test_malformed_list(self, world, monkeypatch):
        monkeypatch.setattr(world, "handler", lambda request: httpx.Response(
            200, headers={"date": format_datetime(world.now, usegmt=True)}, json={"data": []}))
        assert world.run()["stopped"] == "clerk_malformed_list"

    def test_junk_entries_are_skipped(self, world):
        world.add()
        world.users["x"] = "junk"
        result = world.run()
        assert result["skipped"] == 1 and result["warned"] == 1

    def test_server_clock_disagreeing_with_clerk(self, world):
        self._warned(world)
        world.clock_skew = timedelta(days=-700)
        assert world.run()["stopped"] == "clock_unconfirmed"
        assert world.deleted == [] and len(world.emails) == 1

    def test_read_only_clerk_key_sends_nothing(self, world):
        world.add()
        world.fail["patch"] = 403
        assert world.run()["stopped"] == "clerk_patch_403"
        assert world.emails == []

    def test_table_failure_keeps_the_account_for_a_retry(self, world):
        self._warned(world)
        world.table_failure = True
        assert world.run()["delete_failed"] == 1
        assert "user_dormant" in world.users and world.warning()

    def test_time_budget(self, world, monkeypatch):
        self._warned(world)
        monkeypatch.setattr(job, "_TIME_BUDGET_SECONDS", -1)
        assert world.run()["stopped"] == "time_budget"
        assert world.deleted == []


class TestSwitches:
    def test_both_off_is_a_dry_run(self, world, monkeypatch):
        world.add()
        world.run()
        world.add("user_other")
        world.add("user_back")["private_metadata"] = dict(world.users["user_dormant"]["private_metadata"])
        world.sign_in("user_back")
        monkeypatch.delenv("INACTIVE_ACCOUNT_WARNINGS_ENABLED")
        monkeypatch.delenv("INACTIVE_ACCOUNT_DELETION_ENABLED")
        world.writes.clear()
        world.emails.clear()
        result = world.run(days=31)
        assert (world.writes, world.emails, world.deleted) == ([], [], [])
        assert result["delete_due"] == 1 and result["inactive"] == 2

    def test_warnings_only(self, world, monkeypatch):
        monkeypatch.delenv("INACTIVE_ACCOUNT_DELETION_ENABLED")
        world.add()
        world.run()
        assert world.run(days=40)["deleted"] == 0 and len(world.emails) == 1

    def test_deletion_only_never_emails(self, world, monkeypatch):
        monkeypatch.delenv("INACTIVE_ACCOUNT_WARNINGS_ENABLED")
        world.add()
        world.run(days=40)
        assert (world.writes, world.emails, world.deleted) == ([], [], [])

    def test_no_clerk_key(self, world, monkeypatch):
        monkeypatch.delenv("CLERK_SECRET_KEY")
        world.add()
        assert world.run() == {"stopped": "clerk_not_configured"}


class TestCapsAndBreaker:
    def _due(self, world, count, total):
        for number in range(count):
            world.add(f"user_{number}", private_metadata={"inactivity": {
                "warned_at": ms(world.now - timedelta(days=40)),
                "delete_after": ms(world.now - timedelta(days=9)), "message_id": "m"}})
        world.total = total

    def test_too_many_due_deletes_none_and_alerts(self, world, caplog):
        self._due(world, 4, total=40)
        result = world.run()
        assert result["breaker_tripped"] is True and world.deleted == []
        assert "inactivity_deletion_breaker_tripped" in caplog.text

    def test_over_the_cap_deletes_none(self, world):
        self._due(world, 11, total=10_000)
        assert world.run()["breaker_tripped"] is True and world.deleted == []

    def test_most_of_a_tiny_site_deletes_none(self, world):
        self._due(world, 2, total=2)
        assert world.run()["breaker_tripped"] is True and world.deleted == []

    def test_within_limits(self, world):
        self._due(world, 3, total=40)
        assert world.run()["deleted"] == 3

    def test_operator_override_for_a_reviewed_backlog(self, world, monkeypatch):
        self._due(world, 11, total=11)
        monkeypatch.setenv("INACTIVE_ACCOUNT_DELETION_LIMIT", "11")
        assert world.run()["deleted"] == 11

    @pytest.mark.parametrize("total, cap", [(40, 1), (10_000, 5)])
    def test_warnings_per_run(self, world, total, cap):
        for number in range(8):
            world.add(f"user_{number}")
        world.total = total
        assert world.run()["warned"] == cap

    def test_pages(self, world, monkeypatch):
        monkeypatch.setattr(job, "_PAGE_SIZE", 2)
        for number in range(5):
            world.add(f"user_{number}", inactive_for=timedelta(days=1))
        assert world.run()["scanned"] == 5


class TestLeapDay:
    def test_29_february_rolls_forward(self, world):
        last = datetime(2028, 2, 29, 12, 0, tzinfo=timezone.utc)
        world.now = datetime(2030, 2, 28, 14, 0, tzinfo=timezone.utc)
        world.add(inactive_for=world.now - last)
        assert world.run()["inactive"] == 0
        assert world.run(days=1)["inactive"] == 1


class TestThroughTheCronRoute:
    def test_uses_the_delete_account_cascade_and_reports_counts_only(
        self, world, test_client, monkeypatch
    ):
        from tests.test_routes_privacy import ALL_TABLES, CRON_HEADERS, _FakeSupabaseClient

        supabase = _FakeSupabaseClient()
        clerk_deleted = []
        monkeypatch.setenv("CRON_SECRET", "top-secret-cron-value")
        monkeypatch.setattr(routes_privacy_module, "_get_supabase_client", lambda: supabase)
        monkeypatch.setattr(routes_privacy_module, "_delete_clerk_user",
                            lambda uid: (clerk_deleted.append(uid) or True, None))
        world.add()
        world.run()
        world.now += timedelta(days=31)

        response = test_client.get("/api/devtools/retention-enforce", headers=CRON_HEADERS)

        assert response.status_code == 200
        assert clerk_deleted == ["user_dormant"]
        for table in ALL_TABLES:
            assert any(("eq", ("user_id", "user_dormant"), {}) in q.calls for q in supabase.queries[table])
        assert response.get_json()["inactive_accounts"]["deleted"] == 1
        assert EMAIL not in response.text and "user_dormant" not in response.text

    def test_a_crash_in_the_job_leaves_the_retention_steps_green(self, test_client, monkeypatch):
        from tests.test_routes_privacy import CRON_HEADERS, _FakeSupabaseClient

        def boom(_delete):
            raise RuntimeError("user_secret")

        monkeypatch.setenv("CRON_SECRET", "top-secret-cron-value")
        monkeypatch.setattr(routes_privacy_module, "_get_supabase_client", _FakeSupabaseClient)
        monkeypatch.setattr(routes_privacy_module, "run_inactive_accounts", boom)
        response = test_client.get("/api/devtools/retention-enforce", headers=CRON_HEADERS)
        assert response.status_code == 200
        assert response.get_json()["inactive_accounts"] == {"stopped": "error"}


class TestDoubtEndsTheRun:
    def _result(self, world, monkeypatch, override):
        original = world.handler

        def handler(request):
            return override(request) or original(request)

        monkeypatch.setattr(
            job, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
        return world.run()

    @pytest.mark.parametrize("headers", [{}, {"date": "yesterday"}])
    def test_a_missing_or_unreadable_clerk_clock(self, world, monkeypatch, headers):
        world.add()
        result = self._result(world, monkeypatch, lambda r: httpx.Response(
            200, headers=headers, json=[]) if r.url.path == "/v1/users" else None)
        assert result["stopped"] == "clock_unconfirmed"
        assert (world.writes, world.emails, world.deleted) == ([], [], [])

    @pytest.mark.parametrize("body", [[], {}, {"total_count": -1}, {"total_count": "5"}])
    def test_a_malformed_account_total_deletes_nobody(self, world, monkeypatch, body):
        world.add()
        world.run()
        world.now += timedelta(days=31)
        result = self._result(world, monkeypatch, lambda r: httpx.Response(
            200, json=body) if r.url.path == "/v1/users/count" else None)
        assert result["stopped"] == "clerk_malformed_count" and world.deleted == []

    def test_an_account_already_gone_is_not_deleted_again(self, world):
        world.add()
        world.run()
        world.on_get = lambda user_id: world.users.pop(user_id, None)
        result = world.run(days=31)
        assert result["delete_due"] == 1 and result["deleted"] == 0 and world.deleted == []

    def test_an_email_provider_that_keeps_timing_out_stops_the_run(self, world, monkeypatch):
        for n in range(5):
            world.add(f"user_{n}")

        def timeout(request):
            if request.url.host == "api.resend.com":
                raise httpx.ConnectTimeout("to " + EMAIL)

        result = self._result(world, monkeypatch, timeout)
        assert result["stopped"] == "email_failing" and result["email_failed"] == 3
        # No warning is recorded for an email that never left.
        assert [world.warning(f"user_{n}") for n in range(5)] == [None] * 5

    def test_an_unexpected_error_reports_its_type_only(self, world, monkeypatch):
        errors = []
        monkeypatch.setattr(job, "_capture_backend_error", lambda event, err, ctx: errors.append((event, str(err))))

        def boom(request):
            raise httpx.ConnectError("https://api.clerk.com/v1/users/user_secret")

        result = self._result(world, monkeypatch, boom)
        assert result["stopped"] == "error"
        assert errors == [("inactivity_run_failed", "ConnectError")]
