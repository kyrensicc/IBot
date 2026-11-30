import os
import json
import time
from pathlib import Path
import requests

RAPIDAPI_HOST = "instagram-looter2.p.rapidapi.com"
RAPIDAPI_URL = f"https://{RAPIDAPI_HOST}/profile"

USAGE_FILE = Path("api_usage.json")


def _load_usage() -> dict:
    if USAGE_FILE.exists():
        try:
            return json.loads(USAGE_FILE.read_text())
        except (ValueError, OSError):
            pass
    return {"count": 0, "since": time.time()}


def log_api_call() -> None:
    """Increment the persisted API call counter by 1."""
    data = _load_usage()
    data["count"] += 1
    USAGE_FILE.write_text(json.dumps(data))


def get_usage() -> dict:
    """Return the current usage counter and when tracking started."""
    return _load_usage()


def reset_usage() -> None:
    """Reset the usage counter to 0 (e.g. at the start of a new billing cycle)."""
    USAGE_FILE.write_text(json.dumps({"count": 0, "since": time.time()}))


class InstagramStatus:
    """Represents the result of a status check for one username."""

    def __init__(self, username, status, data=None, error=None):
        self.username = username
        self.status = status  # "active" or "unavailable"
        self.data = data or {}
        self.error = error

    @property
    def is_active(self):
        return self.status == "active"

    @property
    def is_unavailable(self):
        return self.status == "unavailable"


def check_instagram_status(username: str) -> InstagramStatus:
    """
    Calls the RapidAPI Instagram Looter endpoint and classifies the result.

    Returns an InstagramStatus with status "active" or "unavailable".
    Raises RuntimeError on network/API errors unrelated to the account's status
    (e.g. auth failures, rate limits, timeouts) so the caller can distinguish
    "account is banned" from "we couldn't check right now".
    """
    api_key = os.getenv("RAPIDAPI_KEY")
    if not api_key:
        raise RuntimeError("RAPIDAPI_KEY is not set in the environment (.env file).")

    log_api_call()

    headers = {
        "Content-Type": "application/json",
        "x-rapidapi-host": RAPIDAPI_HOST,
        "x-rapidapi-key": api_key,
    }

    try:
        resp = requests.get(
            RAPIDAPI_URL,
            headers=headers,
            params={"username": username},
            timeout=30,
        )
    except requests.RequestException as e:
        raise RuntimeError(f"Network error while checking '{username}': {e}")

    # Rate limit / auth issues come back as non-200 in most cases
    if resp.status_code == 429:
        raise RuntimeError("Rate limit hit on the RapidAPI plan. Try again later.")
    if resp.status_code in (401, 403):
        raise RuntimeError("RapidAPI authentication failed. Check your RAPIDAPI_KEY.")

    # NOTE: I haven't seen a real "banned/nonexistent" response from this
    # endpoint yet, so this treats a 404 as unavailable defensively. Verify
    # against a real banned/removed username and adjust if the API behaves
    # differently (e.g. returns 200 with status: false, or a message field).
    if resp.status_code == 404:
        return InstagramStatus(username=username, status="unavailable", error="404 not found")

    try:
        body = resp.json()
    except ValueError:
        body = None

    if resp.status_code >= 500:
        print(f"[instagram_checker] {resp.status_code} error for '{username}'. Response body: {resp.text[:1000]}")
        raise RuntimeError(f"RapidAPI server error (status {resp.status_code}).")

    if body is None:
        raise RuntimeError(f"Unexpected non-JSON response for '{username}'.")

    # Explicit failure shape: {"status": false, ...} — seen on some
    # Looter endpoints for missing/errored lookups.
    if isinstance(body, dict) and body.get("status") is False:
        return InstagramStatus(username=username, status="unavailable", error=body.get("message"))

    # Active accounts: {"status": true, "username": ..., "edge_followed_by": {...}, ...}
    if isinstance(body, dict) and body.get("status") is True and "username" in body:
        return InstagramStatus(username=username, status="active", data=body)

    # Fallback: some responses might omit the "status" wrapper and return
    # the profile fields directly.
    if isinstance(body, dict) and "username" in body:
        return InstagramStatus(username=username, status="active", data=body)

    # Anything else is a shape we don't recognize yet — keep the error short
    # so it never trips Discord's 2000-character message limit downstream.
    snippet = str(body)[:200]
    raise RuntimeError(f"Unrecognized API response for '{username}': {snippet}...")
