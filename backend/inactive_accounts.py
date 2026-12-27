"""
Warn, then delete, accounts that have been inactive for two years.

Run by the daily /api/devtools/retention-enforce job
(backend/routes_privacy.py). Deletion is permanent, so every doubt -- a
missing timestamp, an API error, a clock that disagrees with Clerk's -- ends
in "do not delete". docs/PRIVACY_OPERATIONS.md §5 has the operator's side.

The warning is recorded in the Clerk user's private_metadata:
{"inactivity": {"warned_at", "delete_after", "message_id", "reminded_at"}},
all times in epoch milliseconds.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape
from typing import Any

import httpx

from backend.auth import _is_admin_user
from backend.logging_setup import _capture_backend_error, hash_user_id

_CLERK_API = "https://api.clerk.com/v1"
_RESEND_URL = "https://api.resend.com/emails"
_SITE_URL = "https://shelah.org"

_INACTIVE_YEARS = 2
_NOTICE = timedelta(days=30)
_REMINDER_BEFORE = timedelta(days=7)

_PAGE_SIZE = 500
_MAX_PAGES = 40
_TIME_BUDGET_SECONDS = 30.0
_REQUEST_TIMEOUT_SECONDS = 5.0
# Per run. Deletions: at most _MAX_DELETIONS and at most 5% of all accounts
# (but never under _MIN_ALLOWED, or a small site could delete nothing).
# Warnings are half of that, so the accounts falling due on one day stay under
# the breaker even after a missed run.
_MAX_DELETIONS = 10
_MAX_DELETIONS_OVERRIDE = 100
_MIN_ALLOWED = 3
_MAX_WARNINGS = 20
_MAX_EMAIL_FAILURES = 3
_MAX_CLOCK_SKEW = timedelta(minutes=10)
# Anything earlier is not a real time for this site: most likely seconds where
# milliseconds were meant, which would make every account look ancient.
_EARLIEST_MS = 1_577_836_800_000  # 2020-01-01

_ACTIVITY_FIELDS = ("last_sign_in_at", "last_active_at", "created_at")


class _Stop(Exception):
    """End this run; the next daily run tries again."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=_REQUEST_TIMEOUT_SECONDS)


def _switched_on(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def _to_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _from_ms(value, now: datetime) -> datetime | None:
    """A past Clerk timestamp, or None for anything doubtful."""
    if type(value) is not int or value < _EARLIEST_MS or value > _to_ms(now + timedelta(days=1)):
        return None
    return datetime.fromtimestamp(value / 1000, timezone.utc)


def _inactive_from(last_activity: datetime) -> datetime:
    """The moment an account last active then has been inactive two calendar
    years. 29 February rolls forward to 1 March, never back."""
    year = last_activity.year + _INACTIVE_YEARS
    try:
        return last_activity.replace(year=year)
    except ValueError:
        return last_activity.replace(year=year, month=3, day=1)


def _last_activity(user: dict, now: datetime) -> datetime | None:
    moments = []
    for field in _ACTIVITY_FIELDS:
        moment = _from_ms(user.get(field), now)
        if moment is None:
            return None
        moments.append(moment)
    return max(moments)


def _protected(user: dict) -> bool:
    """Admins, and accounts not positively known to be neither banned nor
    locked: they are left alone (a banned user cannot sign in to cancel)."""
    return (_is_admin_user(user.get("id"))
            or user.get("banned") is not False
            or user.get("locked") is not False)


def _recorded(user: dict) -> bool:
    metadata = user.get("private_metadata")
    return isinstance(metadata, dict) and metadata.get("inactivity") is not None


def _warning(user: dict, now: datetime) -> dict | None:
    """The recorded warning if every part of it makes sense, else None."""
    if not _recorded(user):
        return None
    record = user["private_metadata"]["inactivity"]
    if not isinstance(record, dict) or not record.get("message_id"):
        return None
    warned_at = _from_ms(record.get("warned_at"), now)
    due_ms = record.get("delete_after")
    if warned_at is None or type(due_ms) is not int:
        return None
    if not _to_ms(warned_at + _NOTICE) <= due_ms <= _to_ms(warned_at + _NOTICE + timedelta(days=2)):
        return None
    return {
        "warned_at": warned_at,
        "delete_after": datetime.fromtimestamp(due_ms / 1000, timezone.utc),
        "reminded": record.get("reminded_at") is not None,
    }


def _active_since(warning: dict, last_activity: datetime) -> bool:
    """Has the user done anything since the warning -- or was the account not
    two years inactive when it was warned?"""
    return (last_activity > warning["warned_at"]
            or _inactive_from(last_activity) > warning["warned_at"])


def _deletion_due(user: dict, now: datetime) -> bool:
    if not isinstance(user.get("id"), str) or not user["id"] or _protected(user):
        return False
    last_activity = _last_activity(user, now)
    warning = _warning(user, now)
    if last_activity is None or warning is None:
        return False
    return (not _active_since(warning, last_activity)
            and _inactive_from(last_activity) <= now
            and warning["warned_at"] + _NOTICE <= now
            and warning["delete_after"] <= now)


def _primary_email(user: dict) -> str | None:
    """The primary address, only if Clerk has verified it."""
    primary = user.get("primary_email_address_id")
    for entry in user.get("email_addresses") or []:
        if not isinstance(entry, dict) or not primary or entry.get("id") != primary:
            continue
        verification = entry.get("verification")
        if isinstance(verification, dict) and verification.get("status") == "verified":
            return str(entry.get("email_address") or "").strip() or None
    return None


def _email_text(delete_after: datetime, reminder: bool) -> tuple[str, str, str]:
    """(subject, text, html) of the warning or its reminder."""
    date = f"{delete_after.day} {delete_after:%B %Y}"
    subject = f"Your Sh'elah account will be deleted on {date}"
    if reminder:
        subject = f"Reminder: {subject[0].lower()}{subject[1:]}"
    paragraphs = [
        "Your Sh'elah account has not been used for two years.",
        f"It will be permanently deleted on or after {date}.",
        "This removes your sign-in account and everything saved in it: preferences, "
        "bookmarks, answer history, AI conversations, question summaries, feedback "
        "and usage records. It cannot be undone.",
        "To keep your account, just sign in before that date. That cancels the deletion.",
        "To keep a copy of your data, sign in, open \"Privacy & Data\" in the account "
        "menu and choose \"Download my data\".",
    ]
    text = "\n\n".join(paragraphs + [_SITE_URL])
    html = "".join(f"<p>{escape(p)}</p>" for p in paragraphs)
    html += f'<p><a href="{_SITE_URL}">Sign in at shelah.org</a></p>'
    return subject, text, html


def _retry_is_tomorrow(response: httpx.Response, service: str) -> None:
    # The job runs daily, so any Retry-After is satisfied by stopping here.
    if response.status_code == 429:
        raise _Stop(f"{service}_rate_limited")


class _Run:
    def __init__(self, client: httpx.Client, delete_account, now: datetime, clerk_key: str):
        self.client = client
        self.delete_account = delete_account
        self.now = now
        self.clerk_headers = {"Authorization": f"Bearer {clerk_key}"}
        self.resend_key = (os.environ.get("RESEND_API_KEY") or "").strip()
        self.sender = (os.environ.get("ACCOUNT_EMAIL_FROM") or "").strip()
        self.warnings_on = _switched_on("INACTIVE_ACCOUNT_WARNINGS_ENABLED")
        self.deletion_on = _switched_on("INACTIVE_ACCOUNT_DELETION_ENABLED")
        self.deadline = time.monotonic() + _TIME_BUDGET_SECONDS
        self.email_failures = 0
        self.clock_confirmed = False
        self.counts = dict.fromkeys((
            "scanned", "skipped", "protected", "inactive", "no_email", "email_failed",
            "warned", "reminded", "cancelled", "delete_due", "deleted", "delete_failed",
        ), 0)

    # -- Clerk ---------------------------------------------------------------

    def _check_time(self) -> None:
        if time.monotonic() >= self.deadline:
            raise _Stop("time_budget")

    def _clerk(self, method: str, path: str, **kwargs) -> httpx.Response:
        self._check_time()
        response = self.client.request(
            method, f"{_CLERK_API}{path}", headers=self.clerk_headers, **kwargs)
        _retry_is_tomorrow(response, "clerk")
        if response.status_code != 200 and not (method == "GET" and response.status_code == 404):
            raise _Stop(f"clerk_{method.lower()}_{response.status_code}")
        return response

    def _check_clock(self, response: httpx.Response) -> None:
        """Stop unless this server's clock agrees with Clerk's."""
        try:
            theirs = parsedate_to_datetime(response.headers["date"])
            agrees = abs(theirs - self.now) <= _MAX_CLOCK_SKEW
        except (KeyError, TypeError, ValueError):
            agrees = False
        if not agrees:
            raise _Stop("clock_unconfirmed")
        self.clock_confirmed = True

    def list_users(self) -> list[dict]:
        users: dict[str, dict] = {}
        for page in range(_MAX_PAGES):
            response = self._clerk("GET", "/users", params={
                "limit": _PAGE_SIZE, "offset": page * _PAGE_SIZE,
                "order_by": "+last_active_at",
            })
            if not self.clock_confirmed:
                self._check_clock(response)
            batch = response.json()
            if not isinstance(batch, list):
                raise _Stop("clerk_malformed_list")
            for user in batch:
                if isinstance(user, dict) and isinstance(user.get("id"), str) and user["id"]:
                    users[user["id"]] = user
                else:
                    self.counts["skipped"] += 1
            if len(batch) < _PAGE_SIZE:
                break
        self.counts["scanned"] = len(users)
        return list(users.values())

    def total_users(self) -> int:
        body = self._clerk("GET", "/users/count").json()
        total = body.get("total_count") if isinstance(body, dict) else None
        if type(total) is not int or total < 0:
            raise _Stop("clerk_malformed_count")
        return total

    def fresh_user(self, user_id: str) -> dict | None:
        response = self._clerk("GET", f"/users/{user_id}")
        if response.status_code == 404:
            return None
        user = response.json()
        return user if isinstance(user, dict) and user.get("id") == user_id else None

    def record(self, user_id: str, inactivity: dict | None) -> None:
        """PATCH merges; a null value removes its key."""
        self._clerk("PATCH", f"/users/{user_id}/metadata",
                    json={"private_metadata": {"inactivity": inactivity}})

    def cancel(self, user_id: str) -> None:
        self.record(user_id, None)
        self.counts["cancelled"] += 1

    # -- Email ---------------------------------------------------------------

    @property
    def email_configured(self) -> bool:
        return bool(self.resend_key and self.sender)

    def send(self, user_id: str, to: str, delete_after: datetime, reminder: bool) -> str | None:
        """The provider's message id once it has accepted the email, else None."""
        self._check_time()
        subject, text, html = _email_text(delete_after, reminder)
        key = hashlib.sha256(
            f"{hash_user_id(user_id)}:{'reminder' if reminder else 'warning'}:"
            f"{_to_ms(delete_after)}".encode()).hexdigest()
        message_id = None
        try:
            response = self.client.post(
                _RESEND_URL,
                headers={"Authorization": f"Bearer {self.resend_key}", "Idempotency-Key": key},
                json={"from": self.sender, "to": [to], "subject": subject,
                      "html": html, "text": text},
            )
            _retry_is_tomorrow(response, "email")
            if response.status_code in (200, 201):
                message_id = response.json().get("id")
            failure = f"HTTP {response.status_code}"
        except (httpx.HTTPError, ValueError, AttributeError) as error:
            failure = type(error).__name__
        if message_id:
            self.email_failures = 0
            return str(message_id)
        self.counts["email_failed"] += 1
        self.email_failures += 1
        # Never the response body or exception text: they can hold the address.
        _capture_backend_error("inactivity_email_failed", RuntimeError(failure),
                               {"user_id_hash": hash_user_id(user_id)})
        if self.email_failures >= _MAX_EMAIL_FAILURES:
            raise _Stop("email_failing")
        return None

    # -- The three jobs ------------------------------------------------------

    def cancel_stale(self, users: list[dict]) -> None:
        for user in users:
            if not _recorded(user):
                continue
            last_activity = _last_activity(user, self.now)
            warning = _warning(user, self.now)
            if last_activity is not None and warning is not None and _active_since(warning, last_activity):
                self.cancel(user["id"])

    def delete_due(self, due: list[dict], allowed: int) -> None:
        for listed in due[:allowed]:
            user_id = listed["id"]
            user = self.fresh_user(user_id)
            if user is None:
                continue
            if not _deletion_due(user, self.now):
                last_activity = _last_activity(user, self.now)
                warning = _warning(user, self.now)
                if last_activity and warning and _active_since(warning, last_activity):
                    self.cancel(user_id)
                continue
            self._check_time()
            if self.delete_account(user_id):
                self.counts["deleted"] += 1
            else:
                self.counts["delete_failed"] += 1

    def warn_and_remind(self, users: list[dict], warning_cap: int) -> None:
        # Start of day, so a retry the same day sends an identical email under
        # the same Idempotency-Key.
        today = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        sent = 0
        for user in users:
            last_activity = _last_activity(user, self.now)
            if last_activity is None or _protected(user) or _inactive_from(last_activity) > self.now:
                continue
            warning = _warning(user, self.now)
            if warning is not None and _active_since(warning, last_activity):
                continue  # cancel_stale cleared it; warn afresh tomorrow
            reminder = warning is not None
            if warning is not None and (
                    warning["reminded"]
                    or not warning["delete_after"] - _REMINDER_BEFORE <= self.now < warning["delete_after"]):
                continue
            if sent >= warning_cap:
                continue
            address = _primary_email(user)
            if address is None:
                self.counts["no_email"] += 1
                continue
            if not (self.warnings_on and self.email_configured):
                continue
            user_id = user["id"]
            delete_after = warning["delete_after"] if warning is not None else today + _NOTICE + timedelta(days=1)
            if not reminder:
                # Proves the record can be written before anyone is emailed,
                # so a read-only key cannot mean a fresh warning every day.
                self.record(user_id, None)
            message_id = self.send(user_id, address, delete_after, reminder)
            if message_id is None:
                continue
            sent += 1
            if reminder:
                self.record(user_id, {"reminded_at": _to_ms(self.now)})
                self.counts["reminded"] += 1
            else:
                self.record(user_id, {
                    "warned_at": _to_ms(self.now),
                    "delete_after": _to_ms(delete_after),
                    "message_id": message_id,
                })
                self.counts["warned"] += 1

    def run(self) -> None:
        users = self.list_users()
        for user in users:
            last_activity = _last_activity(user, self.now)
            if last_activity is None:
                self.counts["skipped"] += 1
            elif _protected(user):
                self.counts["protected"] += 1
            elif _inactive_from(last_activity) <= self.now:
                self.counts["inactive"] += 1
        due = [user for user in users if _deletion_due(user, self.now)]
        self.counts["delete_due"] = len(due)
        total = max(self.total_users(), len(users))
        allowed = min(_MAX_DELETIONS, max(_MIN_ALLOWED, total // 20))
        warning_cap = min(_MAX_WARNINGS, max(1, allowed // 2))

        if self.warnings_on or self.deletion_on:
            self.cancel_stale(users)
        if self.deletion_on:
            override = (os.environ.get("INACTIVE_ACCOUNT_DELETION_LIMIT") or "").strip()
            if override.isdigit():
                # The operator has reviewed a backlog and raised the limit.
                allowed = min(int(override), _MAX_DELETIONS_OVERRIDE)
                tripped = len(due) > allowed
            else:
                tripped = len(due) > allowed or (len(due) > 1 and len(due) * 2 > total)
            self.counts["breaker_tripped"] = tripped
            if tripped:
                _capture_backend_error(
                    "inactivity_deletion_breaker_tripped",
                    RuntimeError(f"{len(due)} of {total} accounts due for deletion; limit {allowed}. None deleted."),
                    {"due": len(due), "total": total, "limit": allowed},
                )
            else:
                self.delete_due(due, allowed)
        self.warn_and_remind(users, warning_cap)


def run_inactive_accounts(delete_account) -> dict:
    """One daily pass. ``delete_account(user_id) -> bool`` is the same cascade
    self-serve deletion uses. Returns counts only, never anything personal.

    With both switches off nothing is written or sent: a dry run."""
    clerk_key = (os.environ.get("CLERK_SECRET_KEY") or "").strip()
    if not clerk_key:
        return {"stopped": "clerk_not_configured"}

    with _http_client() as client:
        run = _Run(client, delete_account, _now(), clerk_key)
        result: dict[str, Any] = {
            "warnings_enabled": run.warnings_on,
            "deletion_enabled": run.deletion_on,
            "email_configured": run.email_configured,
        }
        try:
            run.run()
        except _Stop as stop:
            result["stopped"] = str(stop)
        except Exception as error:
            # Type only: an httpx message carries the URL, and so the user id.
            result["stopped"] = "error"
            _capture_backend_error(
                "inactivity_run_failed", RuntimeError(type(error).__name__), {})
        else:
            result["stopped"] = None
        if result["stopped"] not in (None, "error", "time_budget"):
            _capture_backend_error("inactivity_run_stopped", RuntimeError(result["stopped"]), {})
        result.update(run.counts)
        return result
