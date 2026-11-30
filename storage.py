import json
import os
import time
from threading import Lock

DATA_FILE = "tracked_accounts.json"
RECOVERED_FILE = "recovered_accounts.json"
_lock = Lock()


def _load():
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}


def _save(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)


def _load_recovered():
    if not os.path.exists(RECOVERED_FILE):
        return {}
    with open(RECOVERED_FILE, "r") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}


def _save_recovered(data):
    with open(RECOVERED_FILE, "w") as f:
        json.dump(data, f, indent=2)


def track(channel_id: int, username: str, last_status: str):
    """Add a username to the tracked list for a channel."""
    username = username.lower()
    with _lock:
        data = _load()
        channel_key = str(channel_id)
        data.setdefault(channel_key, {})
        data[channel_key][username] = {
            "last_status": last_status,
            "tracked_since": time.time(),
        }
        _save(data)


def untrack(channel_id: int, username: str) -> bool:
    """Remove a username from a channel's tracked list. Returns True if it was tracked."""
    username = username.lower()
    with _lock:
        data = _load()
        channel_key = str(channel_id)
        if channel_key in data and username in data[channel_key]:
            del data[channel_key][username]
            if not data[channel_key]:
                del data[channel_key]
            _save(data)
            return True
        return False


def list_tracked(channel_id: int) -> dict:
    """Return {username: {"last_status": ...}} for a channel."""
    data = _load()
    return data.get(str(channel_id), {})


def all_tracked() -> dict:
    """Return the full {channel_id: {username: {...}}} structure for the monitor loop."""
    return _load()


def update_status(channel_id: int, username: str, new_status: str):
    username = username.lower()
    with _lock:
        data = _load()
        channel_key = str(channel_id)
        if channel_key in data and username in data[channel_key]:
            data[channel_key][username]["last_status"] = new_status
            # Reset the clock so "time taken" reflects time spent in the
            # state that just ended, measured from when it started.
            data[channel_key][username]["tracked_since"] = time.time()
            _save(data)


def get_tracked_since(channel_id: int, username: str) -> float:
    """Return the timestamp (epoch seconds) since the current status began."""
    username = username.lower()
    data = _load()
    channel_key = str(channel_id)
    info = data.get(channel_key, {}).get(username, {})
    return info.get("tracked_since", time.time())


def mark_recovered(channel_id: int, username: str):
    """Record that a username was successfully unbanned in this channel.
    Kept separate from the live tracked-accounts store so !list can show
    both 'currently monitoring' and 'unbanned' sections."""
    username = username.lower()
    with _lock:
        data = _load_recovered()
        channel_key = str(channel_id)
        data.setdefault(channel_key, {})
        data[channel_key][username] = {
            "recovered_at": time.time(),
        }
        _save_recovered(data)


def list_recovered(channel_id: int) -> dict:
    """Return {username: {"recovered_at": ...}} for a channel."""
    data = _load_recovered()
    return data.get(str(channel_id), {})
