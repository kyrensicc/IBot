"""
Renders a profile card (username, photo, posts/followers/following, full name)
as a PNG image, styled like Instagram's own link-preview card.

Used only by the !check command in bot.py.

Requires Playwright with the Chromium browser installed:
    pip install playwright
    playwright install --with-deps chromium

On Railway, the default Nixpacks Python builder does NOT include the system
libraries Chromium needs (libnss3, libatk, etc). You need a Dockerfile-based
deploy instead of Nixpacks — see the Dockerfile provided alongside this file.
"""

import base64
import html
import os
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright

TEMPLATE_PATH = Path(__file__).parent / "card_template.html"

# Render at this pixel density multiple for crisp, antialiased text.
# Discord's client scales its display down for large images automatically,
# so we don't downscale ourselves — that previously made the final image too
# small, forcing Discord to upscale it again and reintroducing blur.
RENDER_SCALE = 3


def _escape(value) -> str:
    """HTML-escape a value and stringify it, defaulting to '?' if falsy."""
    if value is None or value == "":
        return "?"
    return html.escape(str(value))


def _fetch_image_as_data_uri(pic_url: str) -> str:
    """
    Downloads the profile picture server-side (with browser-like headers)
    and returns it as a base64 data: URI.

    Instagram's CDN blocks hotlinked <img> requests that don't carry a
    Referer/User-Agent that looks like it came from instagram.com — which is
    exactly what a headless browser loading raw HTML looks like by default.
    Fetching it ourselves and embedding the bytes directly sidesteps that
    entirely, since the rendered page then makes no external image request.

    Returns an empty string if the download fails, so the caller can fall
    back to the placeholder circle instead of crashing the whole render.
    """
    if not pic_url:
        return ""

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": "https://www.instagram.com/",
    }

    try:
        resp = requests.get(pic_url, headers=headers, timeout=15)
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "image/jpeg")
        b64_data = base64.b64encode(resp.content).decode("ascii")
        return f"data:{content_type};base64,{b64_data}"
    except requests.RequestException as e:
        print(f"[card_renderer] Failed to fetch profile pic: {e}")
        return ""


def render_profile_card_png(username: str, result) -> bytes:
    """
    Fills the card template with this account's data and renders it to a
    PNG (just the card element, no surrounding page background).

    `result` is an InstagramStatus from instagram_checker.check_instagram_status,
    expected to have `.is_active == True` and populated `.data`.

    Returns raw PNG bytes. Raises RuntimeError if rendering fails.
    """
    followers = result.data.get("edge_followed_by", {}).get("count")
    following = result.data.get("edge_follow", {}).get("count")
    posts = result.data.get("edge_owner_to_timeline_media", {}).get("count")
    full_name = result.data.get("full_name") or ""
    pic_url = result.data.get("profile_pic_url_hd") or result.data.get("profile_pic_url") or ""

    pic_data_uri = _fetch_image_as_data_uri(pic_url)

    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    html_content = (
        template
        .replace("__USERNAME__", _escape(username))
        .replace("__POSTS__", _escape(posts))
        .replace("__FOLLOWERS__", _escape(followers))
        .replace("__FOLLOWING__", _escape(following))
        .replace("__FULL_NAME__", _escape(full_name))
        .replace("__PROFILE_PIC__", html.escape(pic_data_uri, quote=True))
    )

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1100, "height": 400}, device_scale_factor=RENDER_SCALE)
            page.set_content(html_content, wait_until="load")
            card = page.locator("#card")
            png_bytes = card.screenshot(omit_background=True)
            browser.close()
            return png_bytes
    except Exception as e:
        raise RuntimeError(f"Failed to render profile card for '{username}': {e}")
