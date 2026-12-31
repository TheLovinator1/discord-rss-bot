from __future__ import annotations

import contextlib
import json
import re
import urllib.parse
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import Any
from typing import cast
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from reader import FeedExistsError
from reader import FeedNotFoundError
from reader import ReaderError

import discord_rss_bot.main as main_module
from discord_rss_bot import feeds
from discord_rss_bot.main import app
from discord_rss_bot.main import create_html_for_feed
from discord_rss_bot.main import get_reader_dependency

if TYPE_CHECKING:
    from pathlib import Path

    from httpx2 import Response
    from reader import Entry
    from reader import Reader
    from reader.types import JSON


client: TestClient = TestClient(app)
webhook_name: str = "Hello, I am a webhook!"
webhook_url: str = "https://discord.com/api/webhooks/1234567890/abcdefghijklmnopqrstuvwxyz"
feed_url: str = "https://lovinator.space/rss_test.xml"
type TestTagValue = str | bool | int | list[dict[str, str]] | JSON | None
type TestKwargValue = str | int | None


def encoded_feed_url(url: str) -> str:
    return urllib.parse.quote(feed_url) if url else ""


def ensure_preview_feed_exists() -> Reader:
    reader: Reader = get_reader_dependency()
    with contextlib.suppress(Exception):
        reader.add_feed(feed_url)
    with contextlib.suppress(Exception):
        reader.update_feed(feed_url)
    return reader


def assert_social_preview_metadata(
    response: Response,
    *,
    title: str,
    description: str,
) -> None:
    assert title in response.text
    assert description in response.text


def test_search() -> None:
    """Test the /search page."""
    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get("/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Delete the webhook if it already exists before we run the test.
    response: Response = client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    assert response.status_code == 200, f"Failed to delete webhook: {response.text}"

    # Add the webhook.
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Add the feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Check that the feed was added.
    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert encoded_feed_url(feed_url) in response.text, f"Feed not found in /: {response.text}"

    # Search for an entry.
    response: Response = client.get(url="/search/?query=a")
    assert response.status_code == 200, f"Failed to search for entry: {response.text}"


def test_add_webhook() -> None:
    """Test the /add_webhook page."""
    # Delete the webhook if it already exists before we run the test.
    response: Response = client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    assert response.status_code == 200, f"Failed to delete webhook: {response.text}"

    # Add the webhook.
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Check that the webhook was added.
    response = client.get(url="/webhooks")
    assert response.status_code == 200, f"Failed to get /webhooks: {response.text}"
    assert webhook_name in response.text, f"Webhook not found in /webhooks: {response.text}"


def test_add_webhook_rejects_invalid_url() -> None:
    """Adding a webhook with a non-URL value should fail validation."""
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": "Invalid URL Hook", "webhook_url": "not-a-url"},
    )

    assert response.status_code == 400, f"Expected invalid webhook URL to be rejected: {response.text}"
    assert "Invalid webhook URL" in response.text


def test_add_webhook_allows_valid_url_after_invalid_attempt() -> None:
    """A rejected invalid webhook URL should not prevent a later valid add."""
    response: Response = client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    assert response.status_code == 200, f"Failed to delete webhook: {response.text}"

    response = client.post(
        url="/add_webhook",
        data={"webhook_name": "Invalid URL Hook", "webhook_url": "not-a-url"},
    )
    assert response.status_code == 400, f"Expected invalid webhook URL to be rejected: {response.text}"
    assert "Invalid webhook URL" in response.text

    response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook after invalid attempt: {response.text}"

    response = client.get(url="/webhooks")
    assert response.status_code == 200, f"Failed to get /webhooks: {response.text}"
    assert webhook_name in response.text, f"Webhook not found in /webhooks: {response.text}"

    response = client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    assert response.status_code == 200, f"Failed to delete webhook: {response.text}"


def test_webhooks_page_handles_invalid_stored_webhook_url() -> None:
    """/webhooks should render even if a malformed webhook URL is present in storage."""
    reader: Reader = get_reader_dependency()
    malformed_webhook_name = "Malformed hook"
    malformed_webhook_url = "definitely-not-a-url"

    reader.set_tag((), "webhooks", [{"name": malformed_webhook_name, "url": malformed_webhook_url}])  # pyright: ignore[reportArgumentType]
    response: Response = client.get(url="/webhooks")

    assert response.status_code == 200, f"/webhooks should not crash for malformed URLs: {response.text}"
    assert malformed_webhook_name in response.text


def test_create_feed() -> None:
    """Test the /create_feed page."""
    # Ensure webhook exists for this test regardless of test order.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get(url="/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Check that the feed was added.
    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert encoded_feed_url(feed_url) in response.text, f"Feed not found in /: {response.text}"


def test_create_feed_suggests_autodiscovered_links() -> None:
    """A page URL that fails to parse should render its advertised feed links."""
    submitted_url = "https://example.com/blog"
    discovered_url = "https://example.com/rss.xml"
    stub_reader = MagicMock()

    def get_tag(resource: str | tuple[()], key: str, default: TestTagValue = None) -> TestTagValue:
        if resource == () and key == "webhooks":
            return [{"name": webhook_name, "url": webhook_url}]
        if resource == () and key == "delivery_mode":
            return "embed"
        return default

    stub_reader.get_tag.side_effect = get_tag
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with patch.object(
            main_module,
            "create_feed",
            side_effect=feeds.FeedUpdateError(
                status_code=404,
                detail="Error updating feed",
                autodiscover_links=[
                    {
                        "href": discovered_url,
                        "title": "Example feed",
                        "type": "application/rss+xml",
                    },
                ],
            ),
        ):
            response: Response = client.post(
                url="/add",
                data={"feed_url": submitted_url, "webhook_dropdown": webhook_name},
            )
    finally:
        app.dependency_overrides = {}

    assert response.status_code == 404
    assert "Discovered feed links" in response.text
    assert "Example feed" in response.text
    assert discovered_url in response.text
    assert "application/rss+xml" in response.text
    assert f'value="{submitted_url}"' in response.text
    assert f'value="{webhook_name}"' in response.text


def test_get() -> None:
    """Test the /create_feed page."""
    # Ensure webhook exists for this test regardless of test order.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get("/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Check that the feed was added.
    response = client.get("/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert encoded_feed_url(feed_url) in response.text, f"Feed not found in /: {response.text}"

    response: Response = client.get(url="/add")
    assert response.status_code == 200, f"/add failed: {response.text}"

    response: Response = client.get(url="/add_webhook")
    assert response.status_code == 200, f"/add_webhook failed: {response.text}"

    response: Response = client.get(url="/blacklist", params={"feed_url": feed_url})
    assert response.status_code == 200, f"/blacklist failed: {response.text}"

    response: Response = client.get(url="/custom", params={"feed_url": feed_url})
    assert response.status_code == 200, f"/custom failed: {response.text}"

    response: Response = client.get(url="/embed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"/embed failed: {response.text}"

    response: Response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"/feed failed: {response.text}"

    response: Response = client.get(url="/")
    assert response.status_code == 200, f"/ failed: {response.text}"

    response: Response = client.get(url="/webhooks")
    assert response.status_code == 200, f"/webhooks failed: {response.text}"

    response = client.get(url="/webhook_entries", params={"webhook_url": webhook_url})
    assert response.status_code == 200, f"/webhook_entries failed: {response.text}"

    response: Response = client.get(url="/whitelist", params={"feed_url": feed_url})
    assert response.status_code == 200, f"/whitelist failed: {response.text}"


def test_dashboard_hides_errors_for_paused_feeds() -> None:
    """Paused feeds should not display errors or count as broken on the dashboard."""
    active_feed = SimpleNamespace(
        url="https://example.com/active.xml",
        title="Active Feed",
        authors_str="",
        updates_enabled=True,
        last_exception=SimpleNamespace(value_str="Active feed failed"),
    )
    paused_feed = SimpleNamespace(
        url="https://example.com/paused.xml",
        title="Paused Feed",
        authors_str="",
        updates_enabled=False,
        last_exception=SimpleNamespace(value_str="Paused feed failed"),
    )

    stub_reader = MagicMock()
    stub_reader.get_feeds.return_value = [active_feed, paused_feed]

    def get_tag(resource: str | tuple[()], key: str, default: TestTagValue = None) -> TestTagValue:
        if resource == () and key == "webhooks":
            return [{"name": webhook_name, "url": webhook_url}]
        if isinstance(resource, str) and key == "webhook":
            return webhook_url
        return default

    stub_reader.get_tag.side_effect = get_tag
    stub_reader.get_feed_counts.return_value = SimpleNamespace(total=2, broken=2, updates_enabled=1)
    stub_reader.get_entry_counts.return_value = SimpleNamespace(total=0, averages=(0, 0, 0))
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        response: Response = client.get(url="/")
    finally:
        app.dependency_overrides = {}

    assert response.status_code == 200
    assert "Active feed failed" in response.text
    assert "Paused feed failed" not in response.text
    assert "Example (2)" in response.text
    assert "1 broken" in response.text
    assert "2 broken" not in response.text


def test_dashboard_hides_domain_feed_count_when_only_one_feed() -> None:
    """A domain group with one feed should not display a redundant count."""
    feed = SimpleNamespace(
        url="https://store.steampowered.com/feeds/news.xml",
        title="Steam Feed",
        authors_str="",
        updates_enabled=True,
        last_exception=None,
    )
    stub_reader = MagicMock()
    stub_reader.get_feeds.return_value = [feed]
    stub_reader.get_tag.side_effect = lambda resource, key, default=None: (
        [{"name": webhook_name, "url": webhook_url}]
        if resource == () and key == "webhooks"
        else webhook_url
        if isinstance(resource, str) and key == "webhook"
        else default
    )
    stub_reader.get_feed_counts.return_value = SimpleNamespace(total=1, broken=0, updates_enabled=1)
    stub_reader.get_entry_counts.return_value = SimpleNamespace(total=0, averages=(0, 0, 0))
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        response: Response = client.get(url="/")
    finally:
        app.dependency_overrides = {}

    assert response.status_code == 200
    assert "Steampowered" in response.text
    assert "Steampowered (1)" not in response.text


def test_dashboard_warns_about_rate_limited_feeds() -> None:
    """Rate-limited feeds should show a delayed update warning on the dashboard."""
    rate_limited_feed = SimpleNamespace(
        url="https://example.com/limited.xml",
        title="Limited Feed",
        authors_str="",
        updates_enabled=True,
        last_exception=None,
        update_history=[SimpleNamespace(metadata=SimpleNamespace(rate_limited=True))],
    )
    stub_reader = MagicMock()
    stub_reader.get_feeds.return_value = [rate_limited_feed]
    stub_reader.get_tag.side_effect = lambda resource, key, default=None: (
        [{"name": webhook_name, "url": webhook_url}]
        if resource == () and key == "webhooks"
        else webhook_url
        if isinstance(resource, str) and key == "webhook"
        else default
    )
    stub_reader.get_feed_counts.return_value = SimpleNamespace(total=1, broken=0, updates_enabled=1)
    stub_reader.get_entry_counts.return_value = SimpleNamespace(total=0, averages=(0, 0, 0))
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        response: Response = client.get(url="/")
    finally:
        app.dependency_overrides = {}

    assert response.status_code == 200
    assert "Rate limited" in response.text


def test_dashboard_warns_about_blocked_rate_limited_feeds() -> None:
    """Blocked feeds whose updates are delayed should show the rate limit warning."""
    blocked_feed = SimpleNamespace(
        url="https://old.reddit.com/user/MeguminShiro.rss",
        title="MeguminShiro",
        authors_str="",
        updates_enabled=True,
        last_exception=SimpleNamespace(
            value_str=(
                "bad HTTP status code: 'https://old.reddit.com/user/MeguminShiro.rss': "
                "403 Client Error: Blocked for url: https://old.reddit.com/login/?reason=lor2"
            ),
        ),
    )
    stub_reader = MagicMock()
    stub_reader.get_feeds.return_value = [blocked_feed]
    stub_reader.get_tag.side_effect = lambda resource, key, default=None: (
        [{"name": webhook_name, "url": webhook_url}]
        if resource == () and key == "webhooks"
        else webhook_url
        if isinstance(resource, str) and key == "webhook"
        else default
    )
    stub_reader.get_feed_counts.return_value = SimpleNamespace(total=1, broken=1, updates_enabled=1)
    stub_reader.get_entry_counts.return_value = SimpleNamespace(total=0, averages=(0, 0, 0))
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        response: Response = client.get(url="/")
    finally:
        app.dependency_overrides = {}

    assert response.status_code == 200
    assert "Rate limited" in response.text


def test_feed_page_warns_about_rate_limited_feeds() -> None:
    """The feed page should explain that rate limiting delayed the next update."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str
        updates_enabled: bool = True
        last_exception: None = None
        added: None = None
        last_updated: None = None
        last_retrieved: None = None
        update_after: None = None
        update_history: list[SimpleNamespace] = field(
            default_factory=lambda: [SimpleNamespace(metadata=SimpleNamespace(rate_limited=True))],
        )

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url="https://example.com/limited.xml", title="Limited Feed")

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def get_tag(self, _resource: str | DummyFeed, key: str, default: TestTagValue = None) -> TestTagValue:
            return {
                "webhooks": [],
                "delivery_mode": "embed",
                "screenshot_layout": "desktop",
                "media_gallery_image_limit": 0,
                "webhook_text_length_limit": 4000,
                "save_sent_webhooks": True,
            }.get(key, default)

        def get_entry_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace(total=0)

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def get_feed_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace()

    stub = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with (
            patch("discord_rss_bot.main.create_html_for_feed", return_value=""),
            patch("discord_rss_bot.main.chromium_availability_error", return_value="Missing libatomic.so.1"),
        ):
            response: Response = client.get(url="/feed", params={"feed_url": stub.feed.url})

        assert response.status_code == 200, f"/feed failed: {response.text}"
        assert "Missing libatomic.so.1" in response.text
        assert "On Arch Linux" in response.text
        assert "Rate limited" in response.text
        assert "next update is delayed" in response.text
    finally:
        app.dependency_overrides = {}


def test_feed_page_warns_about_blocked_rate_limited_feeds() -> None:
    """A blocked feed error should show the delayed update warning on /feed."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str
        updates_enabled: bool = True
        last_exception: SimpleNamespace | None = field(
            default_factory=lambda: SimpleNamespace(
                type_name="ParseError",
                value_str="403 Client Error: Blocked for url: https://old.reddit.com/login/?reason=lor2",
                traceback_str="",
            ),
        )
        added: None = None
        last_updated: None = None
        last_retrieved: None = None
        update_after: None = None

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(
                url="https://old.reddit.com/user/MeguminShiro.rss",
                title="MeguminShiro",
            )

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def get_tag(self, _resource: str | DummyFeed, key: str, default: TestTagValue = None) -> TestTagValue:
            return {
                "webhooks": [],
                "delivery_mode": "embed",
                "screenshot_layout": "desktop",
                "media_gallery_image_limit": 0,
                "webhook_text_length_limit": 4000,
                "save_sent_webhooks": True,
            }.get(key, default)

        def get_entry_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace(total=0)

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def get_feed_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace()

    stub = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.create_html_for_feed", return_value=""):
            response: Response = client.get(url="/feed", params={"feed_url": stub.feed.url})

        assert response.status_code == 200, f"/feed failed: {response.text}"
        assert "Rate limited" in response.text
        assert "next update is delayed" in response.text
    finally:
        app.dependency_overrides = {}


def test_feed_page_shows_steam_thumbnail_hint_for_steam_feeds() -> None:
    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str
        updates_enabled: bool = True
        last_exception: None = None
        added: None = None
        last_updated: None = None
        last_retrieved: None = None
        update_after: None = None

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(
                url="https://store.steampowered.com/feeds/news/app/570/?cc=US&l=english",
                title="Dota 2",
            )

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def get_tag(self, _resource: str | DummyFeed, key: str, default: TestTagValue = None) -> TestTagValue:
            return {
                "webhooks": [],
                "delivery_mode": "embed",
                "screenshot_layout": "desktop",
                "media_gallery_image_limit": 0,
                "webhook_text_length_limit": 4000,
                "save_sent_webhooks": True,
                "steam_game_name": "Dota 2",
            }.get(key, default)

        def get_entry_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace(total=0)

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def get_feed_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace()

    stub = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.create_html_for_feed", return_value=""):
            response: Response = client.get(url="/feed", params={"feed_url": stub.feed.url})

        assert response.status_code == 200, f"/feed failed: {response.text}"
        assert "Dota 2" in response.text
    finally:
        app.dependency_overrides = {}


def test_embed_page_shows_steam_game_name_for_feed_title() -> None:
    """The /embed page's {{feed_title}} preview should show the cached game name."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(
                url="https://store.steampowered.com/feeds/news/app/570/?cc=US&l=english",
                title="570 RSS Feed",
            )

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def get_tag(self, _resource: object, key: str, default: TestTagValue = None) -> TestTagValue:
            return {
                "embed": "",
                "steam_game_name": "Dota 2",
            }.get(key, default)

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

    stub = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        response: Response = client.get(url="/embed", params={"feed_url": stub.feed.url})

        assert response.status_code == 200, f"/embed failed: {response.text}"
        assert "Dota 2" in response.text
    finally:
        app.dependency_overrides = {}


@pytest.mark.parametrize(
    "encoded_url",
    [
        pytest.param(
            "https://gazellegames.net/feeds.php?feed=test&name=Halo%3A+Campaign+Evolved",
            id="percent-encoded-colon",
        ),
        pytest.param(
            "https://example.com/path%2Fwith%2Fslashes?q=val",
            id="percent-encoded-slash",
        ),
        pytest.param(
            "https://example.com/feed?title=A%23B%26C%3D",
            id="percent-encoded-special-chars",
        ),
        pytest.param(
            "https://example.com/feed?name=with+plus+signs",
            id="literal-plus-signs",
        ),
        pytest.param(
            "https://example.com/feed?filter=%7B%22key%22%3A+%22val%22%7D",
            id="percent-encoded-json",
        ),
        pytest.param(
            "https://example.com/feed?redirect=https%3A%2F%2Fother.com%2F",
            id="percent-encoded-nested-url",
        ),
    ],
)
def test_feed_page_with_percent_encoded_url(encoded_url: str) -> None:
    """Feed lookups with percent-encoded URLs should not double-decode them.

    FastAPI already decodes query parameters. Previously, get_feed() called
    urllib.parse.unquote() on the already-decoded value, which caused %3A to
    become : and broke the lookup. This test verifies that all common
    percent-encoded characters survive the query parameter round-trip.
    """

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str
        updates_enabled: bool = True
        last_exception: None = None
        added: None = None
        last_updated: None = None
        last_retrieved: None = None
        update_after: None = None

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url=encoded_url, title="Test Feed")

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url, f"Expected {self.feed.url!r}, got {feed_url!r}"
            return self.feed

        def get_tag(self, _resource: str | DummyFeed, key: str, default: TestTagValue = None) -> TestTagValue:
            return {
                "webhooks": [],
                "delivery_mode": "embed",
                "screenshot_layout": "desktop",
                "media_gallery_image_limit": 0,
                "webhook_text_length_limit": 4000,
                "save_sent_webhooks": True,
            }.get(key, default)

        def get_entry_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace(total=0)

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def get_feed_counts(self, **_kwargs: TestKwargValue) -> SimpleNamespace:
            return SimpleNamespace()

    stub = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.create_html_for_feed", return_value=""):
            response: Response = client.get(url="/feed", params={"feed_url": encoded_url})

        assert response.status_code == 200, f"/feed failed: {response.text}"
    finally:
        app.dependency_overrides = {}


def test_blacklist_page_uses_live_preview_layout() -> None:
    ensure_preview_feed_exists()

    response: Response = client.get(url="/blacklist", params={"feed_url": feed_url})

    assert response.status_code == 200, f"/blacklist failed: {response.text}"
    assert 'hx-get="/blacklist_preview"' in response.text
    assert 'id="filter-preview"' in response.text
    assert "Blacklist Rules" in response.text


def test_whitelist_page_uses_live_preview_layout() -> None:
    ensure_preview_feed_exists()

    response: Response = client.get(url="/whitelist", params={"feed_url": feed_url})

    assert response.status_code == 200, f"/whitelist failed: {response.text}"
    assert 'hx-get="/whitelist_preview"' in response.text
    assert 'id="filter-preview"' in response.text
    assert "Whitelist Rules" in response.text


def test_blacklist_preview_does_not_persist_unsaved_rules() -> None:
    reader: Reader = ensure_preview_feed_exists()
    reader.set_tag(feed_url, "blacklist_title", "saved-blacklist")  # pyright: ignore[reportArgumentType]

    try:
        response: Response = client.get(
            url="/blacklist_preview",
            params={
                "feed_url": feed_url,
                "blacklist_title": "fvnnnfnfdnfdnfd",
            },
        )

        assert response.status_code == 200, f"/blacklist_preview failed: {response.text}"
        assert "Live preview" in response.text
        assert reader.get_tag(feed_url, "blacklist_title", "") == "saved-blacklist"
    finally:
        with contextlib.suppress(Exception):
            reader.delete_tag(feed_url, "blacklist_title")


def test_whitelist_preview_shows_blacklist_precedence() -> None:
    reader: Reader = ensure_preview_feed_exists()
    reader.set_tag(feed_url, "blacklist_title", "fvnnnfnfdnfdnfd")  # pyright: ignore[reportArgumentType]

    try:
        response: Response = client.get(
            url="/whitelist_preview",
            params={
                "feed_url": feed_url,
                "whitelist_title": "fvnnnfnfdnfdnfd",
            },
        )

        assert response.status_code == 200, f"/whitelist_preview failed: {response.text}"
        assert "blacklist overrides whitelist" in response.text
        assert "Skipped" in response.text
    finally:
        with contextlib.suppress(Exception):
            reader.delete_tag(feed_url, "blacklist_title")


def test_blacklist_preview_uses_50_entry_limit() -> None:
    @dataclass(slots=True)
    class DummyContent:
        value: str

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    @dataclass(slots=True)
    class DummyEntry:
        id: str
        feed: DummyFeed
        title: str
        summary: str
        author: str
        authors_str: str
        link: str
        published: datetime | None
        content: list[DummyContent] = field(default_factory=lambda: [DummyContent("content")])

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url="https://example.com/filter-preview.xml", title="Preview Feed")
            self.recorded_limit: int | None = None
            self.entries: list[Entry] = [
                cast(
                    "Entry",
                    DummyEntry(
                        id=f"entry-{index}",
                        feed=self.feed,
                        title=f"Entry {index}",
                        summary=f"Summary {index}",
                        author="Author",
                        authors_str="Author",
                        link=f"https://example.com/entry-{index}",
                        published=datetime(2024, 1, 1, tzinfo=UTC),
                    ),
                )
                for index in range(60)
            ]

        def get_feed(self, _feed_url: str) -> DummyFeed:
            return self.feed

        def get_entries(self, **kwargs: TestKwargValue) -> list[Entry]:
            limit = kwargs.get("limit")
            self.recorded_limit = limit if isinstance(limit, int) else None
            if isinstance(limit, int):
                return self.entries[:limit]
            return self.entries

        def get_tag(self, _resource: str | DummyFeed, _key: str, default: TestTagValue = None) -> TestTagValue:
            return default

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with patch("discord_rss_bot.main.create_html_for_feed", return_value="<div>Rendered</div>"):
            response: Response = client.get(
                url="/blacklist_preview",
                params={"feed_url": stub_reader.feed.url},
            )

        assert response.status_code == 200, f"/blacklist_preview failed: {response.text}"
        assert stub_reader.recorded_limit == 50, (
            f"Expected preview to request 50 entries, got {stub_reader.recorded_limit}"
        )
        assert "50 checked" in response.text
    finally:
        app.dependency_overrides = {}


def test_blacklist_preview_shows_labeled_field_values_for_substring_match() -> None:
    @dataclass(slots=True)
    class DummyContent:
        value: str

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    @dataclass(slots=True)
    class DummyEntry:
        id: str
        feed: DummyFeed
        title: str
        summary: str
        author: str
        authors_str: str
        link: str
        published: datetime | None
        content: list[DummyContent] = field(default_factory=list)

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url="https://example.com/wow.xml", title="Warcraft Feed")
            self.entries: list[Entry] = [
                cast(
                    "Entry",
                    DummyEntry(
                        id="wow-1",
                        feed=self.feed,
                        title="World of Warcraft",
                        summary="<p>Massive MMO news update</p>",
                        author="Legacy Blizzard Author",
                        authors_str="Blizzard Author One, Blizzard Author Two",
                        link="https://example.com/wow-1",
                        published=datetime(2024, 1, 1, tzinfo=UTC),
                        content=[DummyContent("<p>The expansion launches soon.</p>")],
                    ),
                ),
            ]

        def get_feed(self, _feed_url: str) -> DummyFeed:
            return self.feed

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return self.entries

        def get_tag(self, _resource: str | DummyFeed, _key: str, default: TestTagValue = None) -> TestTagValue:
            return default

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with patch("discord_rss_bot.main.create_html_for_feed", return_value="<div>Rendered</div>"):
            response: Response = client.get(
                url="/blacklist_preview",
                params={
                    "feed_url": stub_reader.feed.url,
                    "blacklist_title": "orld",
                },
            )

        assert response.status_code == 200, f"/blacklist_preview failed: {response.text}"
        assert "Skipped" in response.text
        assert "World of Warcraft" in response.text
        assert "Title" in response.text
        assert "Author" in response.text
        assert "Description" in response.text
        assert "Content" in response.text
        assert "filter-preview__field-row" in response.text
        assert "filter-preview__match" in response.text
        assert '<mark class="filter-preview__match filter-preview__match--danger">orld</mark>' in response.text
        assert "Massive MMO news update" in response.text
        assert "The expansion launches soon." in response.text
        assert "By Blizzard Author One, Blizzard Author Two |" in response.text
        assert "Legacy Blizzard Author" not in response.text
    finally:
        app.dependency_overrides = {}


def test_author_templates_render_authors_str() -> None:
    request = SimpleNamespace(url="https://example.com/page", base_url="https://example.com/")
    feed = SimpleNamespace(
        title="Example Feed",
        url="https://example.com/feed.xml",
        author="Legacy Feed Author",
        authors_str="Feed Author One, Feed Author Two",
        added=None,
        last_exception=None,
        last_updated=None,
        link="https://example.com/feed",
        subtitle="",
        updated=None,
        updates_enabled=True,
        user_title="",
        version="atom10",
    )
    entry = SimpleNamespace(
        id="entry-1",
        title="Entry Title",
        link="https://example.com/entry-1",
        author="Legacy Entry Author",
        authors_str="Entry Author One, Entry Author Two",
        added=None,
        content=[],
        important=False,
        published=None,
        read=False,
        read_modified=None,
        summary="Summary",
        updated=None,
    )
    filter_row = SimpleNamespace(
        entry=entry,
        published_label="Never",
        status_class="success",
        status_label="Sent",
        decision=SimpleNamespace(reason="Sent", blacklist_match=None, whitelist_match=None),
        field_rows=[],
        first_image="",
    )
    preview_summary = SimpleNamespace(
        total=1,
        sent=1,
        skipped=0,
        blacklist_matches=0,
        whitelist_matches=0,
    )

    custom_html: str = main_module.templates.get_template("custom.html").render(
        request=request,
        feed=feed,
        entry=entry,
        custom_message="",
    )
    embed_html: str = main_module.templates.get_template("embed.html").render(
        request=request,
        feed=feed,
        entry=entry,
    )
    filter_preview_html: str = main_module.templates.get_template("_filter_preview.html").render(
        feed=feed,
        preview_limit=50,
        preview_summary=preview_summary,
        preview_helper_text="",
        preview_rows=[filter_row],
    )

    for html in (custom_html, embed_html):
        assert "Feed Author One, Feed Author Two" in html
        assert "Entry Author One, Entry Author Two" in html
        assert "Legacy Feed Author" not in html
        assert "Legacy Entry Author" not in html

    assert "By Entry Author One, Entry Author Two |" in filter_preview_html
    assert "Legacy Entry Author" not in filter_preview_html


def test_settings_page_loads() -> None:
    """The settings page should render without errors."""
    response: Response = client.get(url="/settings")
    assert response.status_code == 200, f"/settings failed: {response.text}"


def test_set_global_delivery_mode_stores_value() -> None:
    """POST /set_global_delivery_mode should persist the delivery mode in reader tags."""
    response: Response = client.post(url="/set_global_delivery_mode", data={"delivery_mode": "text"})
    assert response.status_code == 200, f"Failed to set global delivery mode: {response.text}"
    reader: Reader = get_reader_dependency()
    assert reader.get_tag((), "delivery_mode", "") == "text"


def test_set_global_webhook_text_length_limit_stores_value() -> None:
    """POST /set_global_webhook_text_length_limit should persist the limit in reader tags."""
    response: Response = client.post(
        url="/set_global_webhook_text_length_limit",
        data={"text_length_limit": "2500"},
    )
    assert response.status_code == 200, f"Failed to set global webhook text length limit: {response.text}"
    reader: Reader = get_reader_dependency()
    assert reader.get_tag((), "webhook_text_length_limit", 0) == 2500


def test_set_global_delivery_mode_affects_add_page() -> None:
    """Setting the delivery mode should be reflected in the response from /add."""
    reader: Reader = get_reader_dependency()
    reader.set_tag((), "delivery_mode", "text")  # pyright: ignore[reportArgumentType]

    response: Response = client.get(url="/add")
    assert response.status_code == 200, f"/add failed: {response.text}"


def test_navbar_add_feed_visible_only_when_webhooks_exist() -> None:
    reader: Reader = get_reader_dependency()
    reader.set_tag((), "webhooks", [])  # pyright: ignore[reportArgumentType]

    response: Response = client.get(url="/")
    assert response.status_code == 200, f"/ failed: {response.text}"
    assert '<a class="nav-link" href="/add">Add feed</a>' not in response.text
    assert '<a class="nav-link" href="/sent_webhooks">Sent webhooks</a>' not in response.text

    response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    response = client.get(url="/")
    assert response.status_code == 200, f"/ failed: {response.text}"
    assert '<a class="nav-link" href="/add">Add feed</a>' in response.text
    assert '<a class="nav-link" href="/sent_webhooks">Sent webhooks</a>' in response.text

    cleanup_response: Response = client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    assert cleanup_response.status_code == 200, f"Failed to clean up webhook: {cleanup_response.text}"


def test_c3kay_feed_delivery_mode_toggle_routes_update_stored_tags() -> None:
    reader = get_reader_dependency()
    c3kay_feed_url = "https://feeds.c3kay.de/hoyolab-ui-toggle-test.xml"

    with contextlib.suppress(Exception):
        reader.add_feed(c3kay_feed_url)

    response: Response = client.post(url="/use_text", data={"feed_url": c3kay_feed_url})
    assert response.status_code == 200, f"Failed to set text mode: {response.text}"
    assert reader.get_tag(c3kay_feed_url, "delivery_mode") == "text"
    assert reader.get_tag(c3kay_feed_url, "should_send_embed") is False

    response = client.post(url="/use_screenshot_mobile", data={"feed_url": c3kay_feed_url})
    assert response.status_code == 200, f"Failed to set screenshot mobile mode: {response.text}"
    assert reader.get_tag(c3kay_feed_url, "delivery_mode") == "screenshot"
    assert reader.get_tag(c3kay_feed_url, "screenshot_layout") == "mobile"
    assert reader.get_tag(c3kay_feed_url, "should_send_embed") is False

    response = client.post(url="/use_embed", data={"feed_url": c3kay_feed_url})
    assert response.status_code == 200, f"Failed to set embed mode: {response.text}"
    assert reader.get_tag(c3kay_feed_url, "delivery_mode") == "embed"
    assert reader.get_tag(c3kay_feed_url, "should_send_embed") is True


def test_blacklist_page_shows_known_channels_dropdown() -> None:
    reader = get_reader_dependency()
    c3kay_feed_url = "https://feeds.c3kay.de/hoyolab-known-channels-test.xml"

    with contextlib.suppress(Exception):
        reader.add_feed(c3kay_feed_url)

    reader.set_tag(c3kay_feed_url, "hoyolab_known_channels", {"46": "Coff Cafe"})  # pyright: ignore[reportArgumentType]

    response: Response = client.get(url="/blacklist", params={"feed_url": c3kay_feed_url})
    assert response.status_code == 200, f"/blacklist failed: {response.text}"
    assert "Coff Cafe (46)" in response.text
    assert 'id="blacklist_channel_id_picker"' in response.text

    reader.delete_tag(c3kay_feed_url, "hoyolab_known_channels")


def test_whitelist_page_hides_dropdown_when_no_known_channels() -> None:
    c3kay_feed_url = "https://feeds.c3kay.de/hoyolab-no-known-channels-test.xml"
    reader = get_reader_dependency()

    with contextlib.suppress(Exception):
        reader.add_feed(c3kay_feed_url)

    response: Response = client.get(url="/whitelist", params={"feed_url": c3kay_feed_url})
    assert response.status_code == 200, f"/whitelist failed: {response.text}"
    assert "No channels discovered yet for this feed." in response.text
    assert 'id="whitelist_channel_id_picker"' not in response.text


def test_blacklist_channel_id_round_trip() -> None:
    reader = get_reader_dependency()
    c3kay_feed_url = "https://feeds.c3kay.de/hoyolab-channel-roundtrip-test.xml"

    with contextlib.suppress(Exception):
        reader.add_feed(c3kay_feed_url)

    response = client.post(
        url="/blacklist",
        data={"feed_url": c3kay_feed_url, "blacklist_channel_id": "46, 52"},
    )
    assert response.status_code in {200, 303}
    assert reader.get_tag(c3kay_feed_url, "blacklist_channel_id") == "46, 52"

    response = client.get(url="/blacklist", params={"feed_url": c3kay_feed_url})
    assert response.status_code == 200, f"/blacklist failed: {response.text}"
    assert 'value="46, 52"' in response.text


def test_set_feed_save_sent_webhooks_route_updates_stored_tag() -> None:
    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url="https://example.com/feed.xml", title="Example")
            self.tags: dict[tuple[str, str], bool] = {}

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def set_tag(self, resource: str, key: str, value: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
            self.tags[resource, key] = value

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/set_feed_save_sent_webhooks",
                data={"feed_url": stub_reader.feed.url, "enabled": "false"},
                follow_redirects=False,
            )

        assert response.status_code == 303, f"/set_feed_save_sent_webhooks failed: {response.text}"
        assert stub_reader.tags[stub_reader.feed.url, "save_sent_webhooks"] is False
    finally:
        app.dependency_overrides = {}


def test_set_feed_media_gallery_image_limit_route_updates_stored_tag() -> None:
    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url="https://example.com/feed.xml", title="Example")
            self.tags: dict[tuple[str, str], int] = {}

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def set_tag(self, resource: str, key: str, value: int) -> None:
            self.tags[resource, key] = value

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/set_feed_media_gallery_image_limit",
                data={"feed_url": stub_reader.feed.url, "image_limit": "7"},
                follow_redirects=False,
            )

        assert response.status_code == 303, f"/set_feed_media_gallery_image_limit failed: {response.text}"
        assert stub_reader.tags[stub_reader.feed.url, "media_gallery_image_limit"] == 7
    finally:
        app.dependency_overrides = {}


def test_set_feed_webhook_text_length_limit_route_updates_stored_tag() -> None:
    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url="https://example.com/feed.xml", title="Example")
            self.tags: dict[tuple[str, str], int] = {}

        def get_feed(self, feed_url: str) -> DummyFeed:
            assert feed_url == self.feed.url
            return self.feed

        def set_tag(self, resource: str, key: str, value: int) -> None:
            self.tags[resource, key] = value

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/set_feed_webhook_text_length_limit",
                data={"feed_url": stub_reader.feed.url, "text_length_limit": "2500"},
                follow_redirects=False,
            )

        assert response.status_code == 303, f"/set_feed_webhook_text_length_limit failed: {response.text}"
        assert stub_reader.tags[stub_reader.feed.url, "webhook_text_length_limit"] == 2500
    finally:
        app.dependency_overrides = {}


def test_sent_webhooks_view_shows_saved_records() -> None:
    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str

    sent_webhook_url = "https://discord.com/api/webhooks/123/abc"
    sent_feed_url = "https://example.com/feed.xml"

    class StubReader:
        def __init__(self) -> None:
            self.feed = DummyFeed(url=sent_feed_url, title="Example feed")

        def get_tag(
            self,
            resource: str | tuple[()],
            key: str,
            default: JSON = None,
        ) -> JSON:
            if resource == () and key == "sent_webhooks":
                return [
                    {
                        "feed_url": sent_feed_url,
                        "feed_title": "Example feed",
                        "entry_id": "entry-1",
                        "entry_title": "Fixed typo",
                        "entry_link": "https://example.com/entry-1",
                        "webhook_url": sent_webhook_url,
                        "message_id": "message-1",
                        "delivery_mode": "text",
                        "payload": {"content": "Fixed typo", "embeds": [], "attachments": []},
                        "discord_response": {"id": "message-1", "channel_id": "channel-1"},
                        "response_text": '{"id": "message-1", "channel_id": "channel-1"}',
                        "last_updated_at": "2026-05-08T12:00:00+00:00",
                        "last_status_code": 200,
                        "update_count": 1,
                    },
                ]
            if resource == () and key == "webhooks":
                return [{"name": "Main", "url": sent_webhook_url}]
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return [self.feed]

    app.dependency_overrides[get_reader_dependency] = StubReader

    try:
        response: Response = client.get(url="/sent_webhooks")

        assert response.status_code == 200, f"/sent_webhooks failed: {response.text}"
        assert "Fixed typo" in response.text
        assert "message-1" in response.text
        assert "channel-1" in response.text
        assert sent_webhook_url not in response.text
        assert "HTTP 200" in response.text
        assert "Example feed" in response.text
        assert "Main" in response.text
    finally:
        app.dependency_overrides = {}


def test_set_global_screenshot_layout_stores_value() -> None:
    """POST /set_global_screenshot_layout should persist the layout in reader tags."""
    response: Response = client.post(url="/set_global_screenshot_layout", data={"screenshot_layout": "mobile"})
    assert response.status_code == 200, f"Failed to set global screenshot layout: {response.text}"
    reader: Reader = get_reader_dependency()
    assert reader.get_tag((), "screenshot_layout", "") == "mobile"


def test_pause_feed() -> None:
    """Test the /pause_feed page."""
    # Ensure webhook exists for this test regardless of test order.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get(url="/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Unpause the feed if it is paused.
    feeds: Response = client.get(url="/")
    if "Paused" in feeds.text:
        response: Response = client.post(url="/unpause", data={"feed_url": feed_url})
        assert response.status_code == 200, f"Failed to unpause feed: {response.text}"

    # Pause the feed.
    response: Response = client.post(url="/pause", data={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to pause feed: {response.text}"

    # Check that the feed was paused.
    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert encoded_feed_url(feed_url) in response.text, f"Feed not found in /: {response.text}"


def test_unpause_feed() -> None:
    """Test the /unpause_feed page."""
    # Ensure webhook exists for this test regardless of test order.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get("/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Pause the feed if it is unpaused.
    feeds: Response = client.get(url="/")
    if "Paused" not in feeds.text:
        response: Response = client.post(url="/pause", data={"feed_url": feed_url})
        assert response.status_code == 200, f"Failed to pause feed: {response.text}"

    # Unpause the feed.
    response: Response = client.post(url="/unpause", data={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to unpause feed: {response.text}"

    # Check that the feed was unpaused.
    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert encoded_feed_url(feed_url) in response.text, f"Feed not found in /: {response.text}"


def test_remove_feed() -> None:
    """Test the /remove page."""
    # Ensure webhook exists for this test regardless of test order.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get(url="/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Remove the feed.
    response: Response = client.post(url="/remove", data={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to remove feed: {response.text}"

    # Check that the feed was removed.
    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert feed_url not in response.text, f"Feed found in /: {response.text}"


def test_change_feed_url() -> None:
    """Test changing a feed URL from the feed page endpoint."""
    new_feed_url = "https://lovinator.space/rss_test_small.xml"

    # Ensure test feeds do not already exist.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/remove", data={"feed_url": new_feed_url})

    # Ensure webhook exists.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Add the original feed.
    response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Change feed URL.
    response = client.post(
        url="/change_feed_url",
        data={"old_feed_url": feed_url, "new_feed_url": new_feed_url},
    )
    assert response.status_code == 200, f"Failed to change feed URL: {response.text}"

    # New feed should be accessible.
    response = client.get(url="/feed", params={"feed_url": new_feed_url})
    assert response.status_code == 200, f"New feed URL is not accessible: {response.text}"

    # Old feed should no longer be accessible.
    response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 404, "Old feed URL should no longer exist"

    # Cleanup.
    client.post(url="/remove", data={"feed_url": new_feed_url})


def test_change_feed_url_marks_entries_as_read() -> None:
    """After changing a feed URL all entries on the new feed should be marked read to prevent resending."""
    new_feed_url = "https://lovinator.space/rss_test_small.xml"

    # Ensure feeds do not already exist.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/remove", data={"feed_url": new_feed_url})

    # Ensure webhook exists.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    client.post(url="/add_webhook", data={"webhook_name": webhook_name, "webhook_url": webhook_url})

    # Add the original feed.
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Patch reader on the main module so we can observe calls.
    mock_entry_a = MagicMock()
    mock_entry_a.id = "entry-a"
    mock_entry_b = MagicMock()
    mock_entry_b.id = "entry-b"

    real_reader = main_module.get_reader_dependency()

    # Use a no-redirect client so the POST response is inspected directly; the
    # redirect target (/feed?feed_url=…) would 404 because change_feed_url is mocked.
    no_redirect_client = TestClient(app, follow_redirects=False)

    with (
        patch.object(real_reader, "get_entries", return_value=[mock_entry_a, mock_entry_b]) as mock_get_entries,
        patch.object(real_reader, "set_entry_read") as mock_set_read,
        patch.object(real_reader, "update_feed") as mock_update_feed,
        patch.object(real_reader, "change_feed_url"),
    ):
        response = no_redirect_client.post(
            url="/change_feed_url",
            data={"old_feed_url": feed_url, "new_feed_url": new_feed_url},
        )
        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"

        # update_feed should have been called with the new URL.
        mock_update_feed.assert_called_once_with(new_feed_url)

        # get_entries should have been called to fetch unread entries on the new URL.
        mock_get_entries.assert_called_once_with(feed=new_feed_url, read=False)

        # Every returned entry should have been marked as read.
        assert mock_set_read.call_count == 2, f"Expected 2 set_entry_read calls, got {mock_set_read.call_count}"
        mock_set_read.assert_any_call(mock_entry_a, True)
        mock_set_read.assert_any_call(mock_entry_b, True)

    # Cleanup.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/remove", data={"feed_url": new_feed_url})


def test_change_feed_url_empty_old_url_returns_400() -> None:
    """Submitting an empty old_feed_url should return HTTP 400."""
    response: Response = client.post(
        url="/change_feed_url",
        data={"old_feed_url": "   ", "new_feed_url": "https://example.com/feed.xml"},
    )
    assert response.status_code == 400, f"Expected 400 for empty old URL, got {response.status_code}"


def test_change_feed_url_empty_new_url_returns_400() -> None:
    """Submitting a blank new_feed_url should return HTTP 400."""
    response: Response = client.post(
        url="/change_feed_url",
        data={"old_feed_url": feed_url, "new_feed_url": "   "},
    )
    assert response.status_code == 400, f"Expected 400 for blank new URL, got {response.status_code}"


def test_change_feed_url_nonexistent_old_url_returns_404() -> None:
    """Trying to rename a feed that does not exist should return HTTP 404."""
    non_existent = "https://does-not-exist.example.com/rss.xml"
    # Make sure it really is absent.
    client.post(url="/remove", data={"feed_url": non_existent})

    response: Response = client.post(
        url="/change_feed_url",
        data={"old_feed_url": non_existent, "new_feed_url": "https://example.com/new.xml"},
    )
    assert response.status_code == 404, f"Expected 404 for non-existent feed, got {response.status_code}"


def test_change_feed_url_new_url_already_exists_returns_409() -> None:
    """Changing to a URL that is already tracked should return HTTP 409."""
    second_feed_url = "https://example.com/existing.xml"

    class StubReader:
        def change_feed_url(self, _old_url: str, new_url: str) -> None:
            raise feeds.FeedExistsError(new_url)

    app.dependency_overrides[get_reader_dependency] = StubReader
    try:
        response: Response = client.post(
            url="/change_feed_url",
            data={"old_feed_url": feed_url, "new_feed_url": second_feed_url},
        )
    finally:
        app.dependency_overrides = {}

    assert response.status_code == 409, f"Expected 409 when new URL already exists, got {response.status_code}"


def test_change_feed_url_same_url_redirects_without_error() -> None:
    """Changing a feed's URL to itself should redirect cleanly without any error."""
    # Ensure webhook exists.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    client.post(url="/add_webhook", data={"webhook_name": webhook_name, "webhook_url": webhook_url})

    # Add the feed.
    client.post(url="/remove", data={"feed_url": feed_url})
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Submit the same URL as both old and new.
    response = client.post(
        url="/change_feed_url",
        data={"old_feed_url": feed_url, "new_feed_url": feed_url},
    )
    assert response.status_code == 200, f"Expected 200 redirect for same URL, got {response.status_code}"

    # Feed should still be accessible.
    response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"Feed should still exist after no-op URL change: {response.text}"

    # Cleanup.
    client.post(url="/remove", data={"feed_url": feed_url})


def test_delete_webhook() -> None:
    """Test the /delete_webhook page."""
    # Remove the feed if it already exists before we run the test.
    feeds: Response = client.get(url="/webhooks")
    if webhook_url in feeds.text:
        client.post(url="/delete_webhook", data={"webhook_url": webhook_url})

    # Add the webhook.
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Delete the webhook.
    response2: Response = client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    assert response2.status_code == 200, f"Failed to delete webhook: {response2.text}"

    # Check that the webhook was added.
    response3 = client.get(url="/webhooks")
    assert response3.status_code == 200, f"Failed to get /webhooks: {response3.text}"
    assert webhook_name not in response3.text, f"Webhook found in /webhooks: {response3.text}"


def test_attach_feed_webhook_from_index() -> None:
    """Feeds without attached webhook should be attachable from the index page."""
    original_webhook_name = "original-webhook"
    original_webhook_url = "https://discord.com/api/webhooks/111/original"
    replacement_webhook_name = "replacement-webhook"
    replacement_webhook_url = "https://discord.com/api/webhooks/222/replacement"

    # Start clean.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/delete_webhook", data={"webhook_url": original_webhook_url})
    client.post(url="/delete_webhook", data={"webhook_url": replacement_webhook_url})

    # Add a webhook and a feed attached to it.
    response = client.post(
        url="/add_webhook",
        data={"webhook_name": original_webhook_name, "webhook_url": original_webhook_url},
    )
    assert response.status_code == 200, f"Failed to add original webhook: {response.text}"

    response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": original_webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Remove the original webhook so feed becomes "without attached webhook".
    response = client.post(url="/delete_webhook", data={"webhook_url": original_webhook_url})
    assert response.status_code == 200, f"Failed to delete original webhook: {response.text}"

    # Add a replacement webhook we can attach to.
    response = client.post(
        url="/add_webhook",
        data={"webhook_name": replacement_webhook_name, "webhook_url": replacement_webhook_url},
    )
    assert response.status_code == 200, f"Failed to add replacement webhook: {response.text}"

    # The feed should now be listed in "Feeds without attached webhook" section.
    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"
    assert "Feeds without attached webhook:" in response.text
    assert "/attach_feed_webhook" in response.text

    # Attach the feed to the new webhook.
    response = client.post(
        url="/attach_feed_webhook",
        data={"feed_url": feed_url, "webhook_dropdown": replacement_webhook_name, "redirect_to": "/"},
    )
    assert response.status_code == 200, f"Failed to attach feed to webhook: {response.text}"

    reader = get_reader_dependency()
    assert reader.get_tag(feed_url, "webhook", "") == replacement_webhook_url

    # Cleanup.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/delete_webhook", data={"webhook_url": replacement_webhook_url})


def test_attach_feed_webhook_from_feed_page() -> None:
    """Feed detail page should allow attaching/replacing webhook directly."""
    original_webhook_name = "feed-page-original-webhook"
    original_webhook_url = "https://discord.com/api/webhooks/333/original"
    replacement_webhook_name = "feed-page-replacement-webhook"
    replacement_webhook_url = "https://discord.com/api/webhooks/444/replacement"

    # Start clean.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/delete_webhook", data={"webhook_url": original_webhook_url})
    client.post(url="/delete_webhook", data={"webhook_url": replacement_webhook_url})

    # Create two webhooks and attach feed to original.
    response = client.post(
        url="/add_webhook",
        data={"webhook_name": original_webhook_name, "webhook_url": original_webhook_url},
    )
    assert response.status_code == 200, f"Failed to add original webhook: {response.text}"

    response = client.post(
        url="/add_webhook",
        data={"webhook_name": replacement_webhook_name, "webhook_url": replacement_webhook_url},
    )
    assert response.status_code == 200, f"Failed to add replacement webhook: {response.text}"

    response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": original_webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Feed page should show the webhook form and current webhook label.
    response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to get /feed: {response.text}"
    assert "Current webhook:" in response.text
    assert "/attach_feed_webhook" in response.text

    # Reattach to replacement webhook via endpoint used by feed page form.
    response = client.post(
        url="/attach_feed_webhook",
        data={
            "feed_url": feed_url,
            "webhook_dropdown": replacement_webhook_name,
            "redirect_to": f"/feed?feed_url={urllib.parse.quote(feed_url)}",
        },
    )
    assert response.status_code == 200, f"Failed to reattach feed webhook: {response.text}"

    reader = get_reader_dependency()
    assert reader.get_tag(feed_url, "webhook", "") == replacement_webhook_url

    # Cleanup.
    client.post(url="/remove", data={"feed_url": feed_url})
    client.post(url="/delete_webhook", data={"webhook_url": original_webhook_url})
    client.post(url="/delete_webhook", data={"webhook_url": replacement_webhook_url})


def test_update_feed_not_found() -> None:
    """Test updating a non-existent feed."""
    # Generate a feed URL that does not exist
    nonexistent_feed_url = "https://nonexistent-feed.example.com/rss.xml"

    # Try to update the non-existent feed
    response: Response = client.get(url="/update", params={"feed_url": nonexistent_feed_url})

    # Check that it returns a 404 status code
    assert response.status_code == 404, f"Expected 404 for non-existent feed, got: {response.status_code}"
    assert "Feed not found" in response.text


def test_update_feed_error_redirects_with_message() -> None:
    """Feed update failures should redirect back to the feed page instead of returning 500."""

    class StubReader:
        pass

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with (
            patch(
                "discord_rss_bot.main.update_feed_and_collect_modified_entries",
                side_effect=ReaderError("bad HTTP status code: 403 Blocked"),
            ),
            patch("discord_rss_bot.main.update_sent_webhooks_for_modified_entries") as mock_update_webhooks,
        ):
            response: Response = client.get(
                url="/update",
                params={"feed_url": "https://example.com/feed.xml"},
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected redirect after failed update, got: {response.text}"
        location: str = response.headers.get("location", "")
        assert "/feed?feed_url=" in location
        assert "message=" in location
        assert "Failed%20to%20update%20feed" in location
        mock_update_webhooks.assert_not_called()
    finally:
        app.dependency_overrides = {}


def test_update_feed_updates_saved_webhooks_for_modified_entries() -> None:
    class StubReader:
        pass

    stub_reader = StubReader()
    modified_entries = [("https://example.com/feed.xml", "entry-1")]
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader

    try:
        with (
            patch(
                "discord_rss_bot.main.update_feed_and_collect_modified_entries",
                return_value=modified_entries,
            ) as mock_update_feed,
            patch("discord_rss_bot.main.update_sent_webhooks_for_modified_entries") as mock_update_webhooks,
        ):
            response: Response = client.get(
                url="/update",
                params={"feed_url": "https://example.com/feed.xml"},
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected redirect after update, got: {response.text}"
        mock_update_feed.assert_called_once_with(stub_reader, "https://example.com/feed.xml")
        mock_update_webhooks.assert_called_once_with(stub_reader, modified_entries)
    finally:
        app.dependency_overrides = {}


def test_post_entry_send_to_discord() -> None:
    """Test that /post_entry sends an entry to Discord and redirects to the feed page.

    Regression test for the bug where the injected reader was not passed to
    send_entry_to_discord, meaning the dependency-injected reader was silently ignored.
    """
    # Ensure webhook and feed exist.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Retrieve an entry from the feed to get a valid entry ID.
    reader: main_module.Reader = main_module.get_reader_dependency()
    entries: list[Entry] = list(reader.get_entries(feed=feed_url, limit=1))
    assert entries, "Feed should have at least one entry to send"
    entry_to_send: main_module.Entry = entries[0]
    no_redirect_client = TestClient(app, follow_redirects=False)

    # Patch execute_webhook so no real HTTP requests are made to Discord.
    with patch("discord_rss_bot.feeds.execute_webhook") as mock_execute:
        response = no_redirect_client.get(
            url="/post_entry",
            params={"entry_id": entry_to_send.id, "feed_url": feed_url},
        )

    assert response.status_code == 303, f"Expected redirect after sending, got {response.status_code}: {response.text}"
    location: str = response.headers.get("location", "")
    assert "feed?feed_url=" in location, f"Should redirect to feed page, got: {location}"
    assert mock_execute.called, "execute_webhook should have been called to deliver the entry to Discord"

    # Cleanup.
    client.post(url="/remove", data={"feed_url": feed_url})


def test_post_entry_unknown_id_returns_404() -> None:
    """Test that /post_entry returns 404 when the entry ID does not exist."""
    response: Response = client.get(
        url="/post_entry",
        params={"entry_id": "https://nonexistent.example.com/entry-that-does-not-exist"},
    )
    assert response.status_code == 404, f"Expected 404 for unknown entry, got {response.status_code}"


def test_post_entry_uses_feed_url_to_disambiguate_duplicate_ids() -> None:
    """When IDs collide across feeds, /post_entry should pick the entry from provided feed_url."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str

    @dataclass(slots=True)
    class DummyEntry:
        id: str
        feed: DummyFeed
        feed_url: str

    feed_a = "https://example.com/feed-a.xml"
    feed_b = "https://example.com/feed-b.xml"
    shared_id = "https://example.com/shared-entry-id"

    entry_a: Entry = cast("Entry", DummyEntry(id=shared_id, feed=DummyFeed(feed_a), feed_url=feed_a))
    entry_b: Entry = cast("Entry", DummyEntry(id=shared_id, feed=DummyFeed(feed_b), feed_url=feed_b))

    class StubReader:
        def get_entries(self, feed: str | None = None) -> list[Entry]:
            if feed == feed_a:
                return [entry_a]
            if feed == feed_b:
                return [entry_b]
            return [entry_a, entry_b]

    selected_feed_urls: list[str] = []

    def fake_send_entry_to_discord(entry: Entry, reader: Reader) -> None:
        selected_feed_urls.append(entry.feed.url)

    app.dependency_overrides[get_reader_dependency] = StubReader
    no_redirect_client = TestClient(app, follow_redirects=False)

    try:
        with patch("discord_rss_bot.main.send_entry_to_discord", side_effect=fake_send_entry_to_discord):
            response: Response = no_redirect_client.get(
                url="/post_entry",
                params={"entry_id": shared_id, "feed_url": feed_b},
            )

        assert response.status_code == 303, f"Expected redirect after sending, got {response.status_code}"
        assert selected_feed_urls == [feed_b], f"Expected feed-b entry, got: {selected_feed_urls}"

        location = response.headers.get("location", "")
        assert urllib.parse.quote(feed_b) in location, f"Expected redirect to feed-b page, got: {location}"
    finally:
        app.dependency_overrides = {}


def test_navbar_backup_link_hidden_when_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that the backup link is not shown in the navbar when GIT_BACKUP_PATH is not set."""
    # Ensure GIT_BACKUP_PATH is not set
    monkeypatch.delenv("GIT_BACKUP_PATH", raising=False)

    # Get the index page
    response: Response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"

    # Check that the backup button is not in the response
    assert "Backup" not in response.text or 'action="/backup"' not in response.text, (
        "Backup button should not be visible when GIT_BACKUP_PATH is not configured"
    )


def test_navbar_backup_link_visible_when_configured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Test that the backup link is shown in the navbar when GIT_BACKUP_PATH is set."""
    # Set GIT_BACKUP_PATH
    monkeypatch.setenv("GIT_BACKUP_PATH", str(tmp_path))

    # Get the index page
    response: Response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"

    # Check that the backup button is in the response
    assert "Backup" in response.text, "Backup button text should be visible when GIT_BACKUP_PATH is configured"
    assert 'action="/backup"' in response.text, "Backup form should be visible when GIT_BACKUP_PATH is configured"


def test_backup_endpoint_returns_error_when_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that the backup endpoint returns an error when GIT_BACKUP_PATH is not set."""
    # Ensure GIT_BACKUP_PATH is not set
    monkeypatch.delenv("GIT_BACKUP_PATH", raising=False)

    # Try to trigger a backup
    response: Response = client.post(url="/backup")

    # Should redirect to index with error message
    assert response.status_code == 200, f"Failed to post /backup: {response.text}"
    assert "Git backup is not configured" in response.text or "GIT_BACKUP_PATH" in response.text, (
        "Error message about backup not being configured should be shown"
    )


def test_show_more_entries_button_visible_when_many_entries() -> None:
    """Test that the 'Show more entries' button is visible when there are more than 20 entries."""
    # Add the webhook first
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists
    feeds: Response = client.get(url="/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get the feed page
    response: Response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to get /feed: {response.text}"

    # Check if the feed has more than 20 entries by looking at the response
    # The button should be visible if there are more than 20 entries
    # We check for both the button text and the link structure
    if "Show more entries" in response.text:
        # Button is visible - verify it has the correct structure
        assert "starting_after=" in response.text, "Show more entries button should contain starting_after parameter"
        # The button should be a link to the feed page with pagination
        assert (
            f'href="/feed?feed_url={urllib.parse.quote(feed_url)}' in response.text
            or f'href="/feed?feed_url={encoded_feed_url(feed_url)}' in response.text
        ), "Show more entries button should link back to the feed page"


def test_show_more_entries_button_not_visible_when_few_entries() -> None:
    """Test that the 'Show more entries' button is not visible when there are 20 or fewer entries."""
    # Ensure webhook exists for this test regardless of test order.
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Use a feed with very few entries
    small_feed_url = "https://lovinator.space/rss_test_small.xml"

    # Clean up if exists
    client.post(url="/remove", data={"feed_url": small_feed_url})

    # Add a small feed (this may not exist, so this test is conditional)
    response: Response = client.post(url="/add", data={"feed_url": small_feed_url, "webhook_dropdown": webhook_name})

    if response.status_code == 200:
        # Get the feed page
        response: Response = client.get(url="/feed", params={"feed_url": small_feed_url})
        assert response.status_code == 200, f"Failed to get /feed: {response.text}"

        # If the feed has 20 or fewer entries, the button should not be visible
        # We check the total entry count in the page
        if "0 entries" in response.text or " entries)" in response.text:
            # Extract entry count and verify button visibility

            match: re.Match[str] | None = re.search(r"\((\d+) entries\)", response.text)
            if match:
                entry_count = int(match.group(1))
                if entry_count <= 20:
                    assert "Show more entries" not in response.text, (
                        f"Show more entries button should not be visible when there are {entry_count} entries"
                    )

        # Clean up
        client.post(url="/remove", data={"feed_url": small_feed_url})


def test_show_more_entries_pagination_works() -> None:
    """Test that pagination with starting_after parameter works correctly."""
    # Add the webhook first
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists
    feeds: Response = client.get(url="/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get the first page
    response: Response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to get /feed: {response.text}"

    # Check if pagination is available
    if "Show more entries" in response.text and "starting_after=" in response.text:
        # Extract the starting_after parameter from the button link
        match: re.Match[str] | None = re.search(r'starting_after=([^"&]+)', response.text)
        if match:
            starting_after_id: str = match.group(1)

            # Request the second page
            response: Response = client.get(
                url="/feed",
                params={"feed_url": feed_url, "starting_after": starting_after_id},
            )
            assert response.status_code == 200, f"Failed to get paginated feed: {response.text}"

            # Verify we got a valid response (the page should contain entries)
            assert "entries)" in response.text, "Paginated page should show entry count"


def test_show_more_entries_button_context_variable() -> None:
    """Test that the button visibility variable is correctly passed to the template context."""
    # Add the webhook first
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove the feed if it already exists
    feeds: Response = client.get(url="/")
    if feed_url in feeds.text:
        client.post(url="/remove", data={"feed_url": feed_url})

    # Add the feed
    response: Response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get the feed page
    response: Response = client.get(url="/feed", params={"feed_url": feed_url})
    assert response.status_code == 200, f"Failed to get /feed: {response.text}"

    # Extract the total entries count from the page
    match: re.Match[str] | None = re.search(r"\((\d+) entries\)", response.text)
    if match:
        entry_count = int(match.group(1))

        # If more than 20 entries, button should be visible
        if entry_count > 20:
            assert "Show more entries" in response.text, (
                f"Button should be visible when there are {entry_count} entries (more than 20)"
            )
        # If 20 or fewer entries, button should not be visible
        else:
            assert "Show more entries" not in response.text, (
                f"Button should not be visible when there are {entry_count} entries (20 or fewer)"
            )


def test_create_html_marks_entries_from_another_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Entries from another feed should be marked in /feed html output."""

    @dataclass(slots=True)
    class DummyContent:
        value: str

    @dataclass(slots=True)
    class DummyFeed:
        url: str

    @dataclass(slots=True)
    class DummyEntry:
        feed: DummyFeed
        id: str
        original_feed_url: str | None = None
        link: str = "https://example.com/post"
        title: str = "Example title"
        author: str = "Legacy Author"
        authors_str: str = "Author One, Author Two"
        summary: str = "Summary"
        content: list[DummyContent] = field(default_factory=lambda: [DummyContent("Content")])
        published: None = None

        def __post_init__(self) -> None:
            if self.original_feed_url is None:
                self.original_feed_url = self.feed.url

    selected_feed_url = "https://example.com/feed-a.xml"
    same_feed_entry = DummyEntry(DummyFeed(selected_feed_url), "same")
    # feed.url matches selected feed, but original_feed_url differs; marker should still show.
    other_feed_entry = DummyEntry(
        DummyFeed(selected_feed_url),
        "other",
        original_feed_url="https://example.com/feed-b.xml",
    )

    monkeypatch.setattr(
        "discord_rss_bot.main.replace_tags_in_text_message",
        lambda _entry, **_kwargs: "Rendered content",
    )
    monkeypatch.setattr("discord_rss_bot.main.entry_is_blacklisted", lambda _entry, **_kwargs: False)
    monkeypatch.setattr("discord_rss_bot.main.entry_is_whitelisted", lambda _entry, **_kwargs: False)

    same_feed_entry_typed: Entry = cast("Entry", same_feed_entry)
    other_feed_entry_typed: Entry = cast("Entry", other_feed_entry)

    html: str = create_html_for_feed(
        reader=MagicMock(),
        current_feed_url=selected_feed_url,
        entries=[
            same_feed_entry_typed,
            other_feed_entry_typed,
        ],
    )

    assert "From another feed: https://example.com/feed-b.xml" in html
    assert "From another feed: https://example.com/feed-a.xml" not in html
    assert "By Author One, Author Two @" in html
    assert "By Legacy Author @" not in html


@patch("discord_rss_bot.main.httpx2.get")
def test_get_data_from_hook_url_fetches_metadata_with_httpx2(mock_get: MagicMock) -> None:
    hook_url = "https://discord.com/api/webhooks/123/token"
    response = MagicMock(is_success=True)
    response.text = (
        '{"type": 1, "id": "123", "name": "Discord Hook", "avatar": "avatar", '
        '"channel_id": "456", "guild_id": "789", "token": "token"}'
    )
    mock_get.return_value = response
    main_module.get_data_from_hook_url.cache_clear()

    hook_info = main_module.get_data_from_hook_url("Saved Hook", f" {hook_url} ")

    mock_get.assert_called_once_with(hook_url, timeout=10.0)
    assert hook_info.custom_name == "Saved Hook"
    assert hook_info.name == "Discord Hook"
    assert hook_info.channel_id == "456"
    main_module.get_data_from_hook_url.cache_clear()


@patch("discord_rss_bot.main.httpx2.get")
def test_resolve_final_feed_url_follows_redirects_with_httpx2(mock_get: MagicMock) -> None:
    response = MagicMock(is_success=True)
    response.url = "https://example.com/final.xml"
    mock_get.return_value = response

    resolved_url, error = main_module.resolve_final_feed_url(" https://example.com/original.xml ")

    mock_get.assert_called_once_with("https://example.com/original.xml", follow_redirects=True, timeout=10.0)
    assert resolved_url == "https://example.com/final.xml"
    assert error is None


def test_webhook_entries_webhook_not_found() -> None:
    """Test webhook_entries endpoint returns 404 when webhook doesn't exist."""
    nonexistent_webhook_url = "https://discord.com/api/webhooks/999999/nonexistent"

    response: Response = client.get(
        url="/webhook_entries",
        params={"webhook_url": nonexistent_webhook_url},
    )

    assert response.status_code == 404, f"Expected 404 for non-existent webhook, got: {response.status_code}"
    assert "Webhook not found" in response.text


def test_webhook_entries_no_feeds() -> None:
    """Test webhook_entries endpoint displays message when webhook has no feeds."""
    # Clean up any existing feeds first
    client.post(url="/remove", data={"feed_url": feed_url})

    # Clean up and create a webhook
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Get webhook_entries without adding any feeds
    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
    assert webhook_name in response.text, "Webhook name not found in response"
    assert "No feeds found" in response.text or "Add feeds" in response.text, "Expected message about no feeds"


def test_webhook_entries_no_feeds_still_shows_webhook_settings() -> None:
    """The webhook detail view should show settings/actions even with no attached feeds."""
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
    assert "Settings" in response.text, "Expected settings card on webhook detail view"
    assert "Modify Webhook" in response.text, "Expected modify form on webhook detail view"
    assert "Delete Webhook" in response.text, "Expected delete action on webhook detail view"
    assert "Back to dashboard" in response.text, "Expected dashboard navigation link"
    assert "All webhooks" in response.text, "Expected all webhooks navigation link"
    assert f'name="old_hook" value="{webhook_url}"' in response.text, "Expected old_hook hidden input"
    assert f'value="/webhook_entries?webhook_url={urllib.parse.quote(webhook_url)}"' in response.text, (
        "Expected modify form to redirect back to the current webhook detail view"
    )


def test_webhook_entries_with_feeds_no_entries() -> None:
    """Test webhook_entries endpoint when webhook has feeds but no entries yet."""
    # Clean up and create fresh webhook
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Use a feed URL that exists but has no entries (or clean feed)
    empty_feed_url = "https://lovinator.space/empty_feed.xml"
    client.post(url="/remove", data={"feed_url": empty_feed_url})

    # Add the feed
    response = client.post(
        url="/add",
        data={"feed_url": empty_feed_url, "webhook_dropdown": webhook_name},
    )

    # Get webhook_entries
    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
    assert webhook_name in response.text, "Webhook name not found in response"

    # Clean up
    client.post(url="/remove", data={"feed_url": empty_feed_url})


def test_webhook_entries_with_entries() -> None:
    """Test webhook_entries endpoint displays entries correctly."""
    # Clean up and create webhook
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove and add the feed
    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(
        url="/add",
        data={"feed_url": feed_url, "webhook_dropdown": webhook_name},
    )
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get webhook_entries
    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
    assert webhook_name in response.text, "Webhook name not found in response"
    # Should show entries (the feed has entries)
    assert "total from" in response.text, "Expected to see entry count"
    assert "Modify Webhook" in response.text, "Expected webhook settings to be visible"
    assert "Attached feeds" in response.text, "Expected attached feeds section to be visible"


def test_webhook_entries_shows_attached_feed_link() -> None:
    """The webhook detail view should list attached feeds linking to their feed pages."""
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(
        url="/add",
        data={"feed_url": feed_url, "webhook_dropdown": webhook_name},
    )
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
    assert f"/feed?feed_url={urllib.parse.quote(feed_url)}" in response.text, (
        "Expected attached feed to link to its feed detail page"
    )
    assert "Latest entries" in response.text, "Expected latest entries heading on webhook detail view"

    client.post(url="/remove", data={"feed_url": feed_url})


def test_webhook_entries_multiple_feeds() -> None:
    """Test webhook_entries endpoint shows feed count correctly."""
    # Clean up and create webhook
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove and add feed
    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(
        url="/add",
        data={"feed_url": feed_url, "webhook_dropdown": webhook_name},
    )
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get webhook_entries
    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
    assert webhook_name in response.text, "Webhook name not found in response"
    # Should show entries and feed count
    assert "feed" in response.text.lower(), "Expected to see feed information"

    # Clean up
    client.post(url="/remove", data={"feed_url": feed_url})


def test_webhook_entries_sort_newest_and_non_null_published_first() -> None:
    """Webhook entries should be sorted newest-first with published=None entries placed last."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str | None = None
        updates_enabled: bool = True
        last_exception: None = None

    @dataclass(slots=True)
    class DummyEntry:
        id: str
        feed: DummyFeed
        published: datetime | None

    dummy_feed = DummyFeed(url="https://example.com/feed.xml", title="Example Feed")

    # Intentionally unsorted input with two dated entries and two undated entries.
    unsorted_entries: list[Entry] = [
        cast("Entry", DummyEntry(id="old", feed=dummy_feed, published=datetime(2024, 1, 1, tzinfo=UTC))),
        cast("Entry", DummyEntry(id="none-1", feed=dummy_feed, published=None)),
        cast("Entry", DummyEntry(id="new", feed=dummy_feed, published=datetime(2024, 2, 1, tzinfo=UTC))),
        cast("Entry", DummyEntry(id="none-2", feed=dummy_feed, published=None)),
    ]

    class StubReader:
        def get_tag(
            self,
            resource: str | tuple[()] | DummyFeed,
            key: str,
            default: TestTagValue = None,
        ) -> TestTagValue:
            if resource == () and key == "webhooks":
                return [{"name": webhook_name, "url": webhook_url}]
            if key == "webhook" and isinstance(resource, str):
                return webhook_url
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return [dummy_feed]

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return unsorted_entries

    observed_order: list[str] = []

    def capture_entries(*, reader: Reader, entries: list[Entry], current_feed_url: str = "") -> str:
        del reader, current_feed_url
        observed_order.extend(entry.id for entry in entries)
        return ""

    app.dependency_overrides[get_reader_dependency] = StubReader
    try:
        with (
            patch(
                "discord_rss_bot.main.get_data_from_hook_url",
                return_value=main_module.WebhookInfo(custom_name=webhook_name, url=webhook_url),
            ),
            patch("discord_rss_bot.main.create_html_for_feed", side_effect=capture_entries),
        ):
            response: Response = client.get(
                url="/webhook_entries",
                params={"webhook_url": webhook_url},
            )

        assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"
        assert observed_order == ["new", "old", "none-1", "none-2"], (
            "Expected newest published entries first and published=None entries last"
        )
    finally:
        app.dependency_overrides = {}


def test_webhook_entries_pagination() -> None:
    """Test webhook_entries endpoint pagination functionality."""
    # Clean up and create webhook
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove and add the feed
    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(
        url="/add",
        data={"feed_url": feed_url, "webhook_dropdown": webhook_name},
    )
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get first page of webhook_entries
    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries: {response.text}"

    # Check if pagination button is shown when there are many entries
    # The button should be visible if total_entries > 20 (entries_per_page)
    if "Load More Entries" in response.text:
        # Extract the starting_after parameter from the pagination form
        # This is a simple check that pagination elements exist
        assert 'name="starting_after"' in response.text, "Expected pagination form with starting_after parameter"

    # Clean up
    client.post(url="/remove", data={"feed_url": feed_url})


def test_webhook_entries_url_encoding() -> None:
    """Test webhook_entries endpoint handles URL encoding correctly."""
    # Clean up and create webhook
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    # Remove and add the feed
    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(
        url="/add",
        data={"feed_url": feed_url, "webhook_dropdown": webhook_name},
    )
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    # Get webhook_entries with URL-encoded webhook URL
    response = client.get(
        url="/webhook_entries",
        params={"webhook_url": webhook_url},
    )

    assert response.status_code == 200, f"Failed to get /webhook_entries with encoded URL: {response.text}"
    assert webhook_name in response.text, "Webhook name not found in response"

    # Clean up
    client.post(url="/remove", data={"feed_url": feed_url})


def test_dashboard_webhook_name_links_to_webhook_detail() -> None:
    """Webhook names on the dashboard should open the webhook detail view."""
    client.post(url="/delete_webhook", data={"webhook_url": webhook_url})
    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    client.post(url="/remove", data={"feed_url": feed_url})
    response = client.post(url="/add", data={"feed_url": feed_url, "webhook_dropdown": webhook_name})
    assert response.status_code == 200, f"Failed to add feed: {response.text}"

    response = client.get(url="/")
    assert response.status_code == 200, f"Failed to get /: {response.text}"

    expected_link = f"/webhook_entries?webhook_url={urllib.parse.quote(webhook_url)}"
    assert expected_link in response.text, "Expected dashboard webhook link to point to the webhook detail view"

    client.post(url="/remove", data={"feed_url": feed_url})


def test_modify_webhook_redirects_back_to_webhook_detail() -> None:
    """Webhook updates from the detail view should redirect back to that view with the new URL."""
    original_webhook_url = "https://discord.com/api/webhooks/1234567890/abcdefghijklmnopqrstuvwxyz"
    new_webhook_url = "https://discord.com/api/webhooks/1234567890/updated-token"

    client.post(url="/delete_webhook", data={"webhook_url": original_webhook_url})
    client.post(url="/delete_webhook", data={"webhook_url": new_webhook_url})


def test_modify_webhook_triggers_git_backup_commit() -> None:
    """Modifying a webhook URL should record a state change for git backup."""
    original_webhook_url = "https://discord.com/api/webhooks/1234567890/abcdefghijklmnopqrstuvwxyz"
    new_webhook_url = "https://discord.com/api/webhooks/1234567890/updated-token"

    client.post(url="/delete_webhook", data={"webhook_url": original_webhook_url})
    client.post(url="/delete_webhook", data={"webhook_url": new_webhook_url})

    response: Response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": original_webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    no_redirect_client = TestClient(app, follow_redirects=False)
    with patch("discord_rss_bot.main.commit_state_change") as mock_commit_state_change:
        response = no_redirect_client.post(
            url="/modify_webhook",
            data={
                "old_hook": original_webhook_url,
                "new_hook": new_webhook_url,
                "redirect_to": f"/webhook_entries?webhook_url={urllib.parse.quote(original_webhook_url)}",
            },
        )

    assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
    assert mock_commit_state_change.call_count == 1, "Expected webhook modification to trigger git backup commit"

    client.post(url="/delete_webhook", data={"webhook_url": new_webhook_url})

    response = client.post(
        url="/add_webhook",
        data={"webhook_name": webhook_name, "webhook_url": original_webhook_url},
    )
    assert response.status_code == 200, f"Failed to add webhook: {response.text}"

    no_redirect_client = TestClient(app, follow_redirects=False)
    response = no_redirect_client.post(
        url="/modify_webhook",
        data={
            "old_hook": original_webhook_url,
            "new_hook": new_webhook_url,
            "redirect_to": f"/webhook_entries?webhook_url={urllib.parse.quote(original_webhook_url)}",
        },
    )

    assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
    assert response.headers["location"] == (f"/webhook_entries?webhook_url={urllib.parse.quote(new_webhook_url)}"), (
        f"Unexpected redirect location: {response.headers['location']}"
    )

    client.post(url="/delete_webhook", data={"webhook_url": new_webhook_url})


def test_webhook_entries_mass_update_preview_shows_old_and_new_urls() -> None:
    """Preview should list old->new feed URLs for webhook bulk replacement."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str | None = None
        updates_enabled: bool = True
        last_exception: None = None

    class StubReader:
        def __init__(self) -> None:
            self._feeds: list[DummyFeed] = [
                DummyFeed(url="https://old.example.com/rss/a.xml", title="A"),
                DummyFeed(url="https://old.example.com/rss/b.xml", title="B"),
                DummyFeed(url="https://unchanged.example.com/rss/c.xml", title="C"),
            ]

        def get_tag(
            self,
            resource: str | tuple[()] | DummyFeed,
            key: str,
            default: TestTagValue = None,
        ) -> TestTagValue:
            if resource == () and key == "webhooks":
                return [{"name": webhook_name, "url": webhook_url}]
            if key == "webhook" and isinstance(resource, str):
                if resource.startswith("https://old.example.com"):
                    return webhook_url
                if resource.startswith("https://unchanged.example.com"):
                    return webhook_url
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return self._feeds

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

    app.dependency_overrides[get_reader_dependency] = StubReader
    try:
        with (
            patch(
                "discord_rss_bot.main.get_data_from_hook_url",
                return_value=main_module.WebhookInfo(custom_name=webhook_name, url=webhook_url),
            ),
            patch(
                "discord_rss_bot.main.resolve_final_feed_url",
                side_effect=lambda url: (url.replace("old.example.com", "new.example.com"), None),
            ),
        ):
            response: Response = client.get(
                url="/webhook_entries",
                params={
                    "webhook_url": webhook_url,
                    "replace_from": "old.example.com",
                    "replace_to": "new.example.com",
                    "resolve_urls": "true",
                },
            )

        assert response.status_code == 200, f"Failed to get preview: {response.text}"
        assert "Mass update feed URLs" in response.text
        assert "old.example.com/rss/a.xml" in response.text
        assert "new.example.com/rss/a.xml" in response.text
        assert "Will update" in response.text
        assert "Matched: 2" in response.text
        assert "Will update: 2" in response.text
    finally:
        app.dependency_overrides = {}


def test_bulk_change_feed_urls_updates_matching_feeds() -> None:
    """Mass updater should change all matching feed URLs for a webhook."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str

    class StubReader:
        def __init__(self) -> None:
            self._feeds = [
                DummyFeed(url="https://old.example.com/rss/a.xml"),
                DummyFeed(url="https://old.example.com/rss/b.xml"),
                DummyFeed(url="https://unchanged.example.com/rss/c.xml"),
            ]
            self.change_calls: list[tuple[str, str]] = []
            self.updated_feeds: list[str] = []

        def get_tag(
            self,
            resource: str | tuple[()] | DummyFeed,
            key: str,
            default: TestTagValue = None,
        ) -> TestTagValue:
            if resource == () and key == "webhooks":
                return [{"name": webhook_name, "url": webhook_url}]
            if key == "webhook" and isinstance(resource, str):
                return webhook_url
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return self._feeds

        def change_feed_url(self, old_url: str, new_url: str) -> None:
            self.change_calls.append((old_url, new_url))

        def update_feed(self, feed_url: str) -> None:
            self.updated_feeds.append(feed_url)

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def set_entry_read(self, _entry: Entry, _value: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
            return

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader
    no_redirect_client = TestClient(app, follow_redirects=False)

    try:
        with patch(
            "discord_rss_bot.main.resolve_final_feed_url",
            side_effect=lambda url: (url.replace("old.example.com", "new.example.com"), None),
        ):
            response: Response = no_redirect_client.post(
                url="/bulk_change_feed_urls",
                data={
                    "webhook_url": webhook_url,
                    "replace_from": "old.example.com",
                    "replace_to": "new.example.com",
                    "resolve_urls": "true",
                },
            )

        assert response.status_code == 303, f"Expected redirect, got {response.status_code}: {response.text}"
        assert "Updated%202%20feed%20URL%28s%29" in response.headers.get("location", "")
        assert sorted(stub_reader.change_calls) == sorted([
            ("https://old.example.com/rss/a.xml", "https://new.example.com/rss/a.xml"),
            ("https://old.example.com/rss/b.xml", "https://new.example.com/rss/b.xml"),
        ])
        assert sorted(stub_reader.updated_feeds) == sorted([
            "https://new.example.com/rss/a.xml",
            "https://new.example.com/rss/b.xml",
        ])
    finally:
        app.dependency_overrides = {}


def test_webhook_entries_mass_update_preview_fragment_endpoint() -> None:
    """HTMX preview endpoint should render only the mass-update preview fragment."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str
        title: str | None = None
        updates_enabled: bool = True
        last_exception: None = None

    class StubReader:
        def __init__(self) -> None:
            self._feeds: list[DummyFeed] = [
                DummyFeed(url="https://old.example.com/rss/a.xml", title="A"),
                DummyFeed(url="https://old.example.com/rss/b.xml", title="B"),
            ]

        def get_tag(self, resource: str | DummyFeed, key: str, default: TestTagValue = None) -> TestTagValue:
            if key == "webhook" and isinstance(resource, str):
                return webhook_url
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return self._feeds

    app.dependency_overrides[get_reader_dependency] = StubReader
    try:
        with patch(
            "discord_rss_bot.main.resolve_final_feed_url",
            side_effect=lambda url: (url.replace("old.example.com", "new.example.com"), None),
        ):
            response: Response = client.get(
                url="/webhook_entries_mass_update_preview",
                params={
                    "webhook_url": webhook_url,
                    "replace_from": "old.example.com",
                    "replace_to": "new.example.com",
                    "resolve_urls": "true",
                },
            )

        assert response.status_code == 200, f"Failed to get HTMX preview fragment: {response.text}"
        assert "Will update: 2" in response.text
        assert "<table" in response.text
        assert "Mass update feed URLs" not in response.text, "Fragment should not include full page wrapper text"
    finally:
        app.dependency_overrides = {}


def test_bulk_change_feed_urls_force_update_overwrites_conflict() -> None:  # ruff:ignore[complex-structure]
    """Force update should overwrite conflicting target URLs instead of skipping them."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str

    class StubReader:
        def __init__(self) -> None:
            self._feeds = [
                DummyFeed(url="https://old.example.com/rss/a.xml"),
                DummyFeed(url="https://new.example.com/rss/a.xml"),
            ]
            self.delete_calls: list[str] = []
            self.change_calls: list[tuple[str, str]] = []

        def get_tag(
            self,
            resource: str | tuple[()] | DummyFeed,
            key: str,
            default: TestTagValue = None,
        ) -> TestTagValue:
            if resource == () and key == "webhooks":
                return [{"name": webhook_name, "url": webhook_url}]
            if key == "webhook" and isinstance(resource, str):
                return webhook_url
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return self._feeds

        def delete_feed(self, feed_url: str) -> None:
            self.delete_calls.append(feed_url)

        def change_feed_url(self, old_url: str, new_url: str) -> None:
            self.change_calls.append((old_url, new_url))

        def update_feed(self, _feed_url: str) -> None:
            return

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def set_entry_read(self, _entry: Entry, _value: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
            return

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader
    no_redirect_client = TestClient(app, follow_redirects=False)

    try:
        with patch(
            "discord_rss_bot.main.resolve_final_feed_url",
            side_effect=lambda url: (url.replace("old.example.com", "new.example.com"), None),
        ):
            response: Response = no_redirect_client.post(
                url="/bulk_change_feed_urls",
                data={
                    "webhook_url": webhook_url,
                    "replace_from": "old.example.com",
                    "replace_to": "new.example.com",
                    "resolve_urls": "true",
                    "force_update": "true",
                },
            )

        assert response.status_code == 303, f"Expected redirect, got {response.status_code}: {response.text}"
        assert stub_reader.delete_calls == ["https://new.example.com/rss/a.xml"]
        assert stub_reader.change_calls == [
            (
                "https://old.example.com/rss/a.xml",
                "https://new.example.com/rss/a.xml",
            ),
        ]
        assert "Force%20overwrote%201" in response.headers.get("location", "")
    finally:
        app.dependency_overrides = {}


def test_bulk_change_feed_urls_force_update_ignores_resolution_error() -> None:
    """Force update should proceed even when URL resolution returns an error (e.g. HTTP 404)."""

    @dataclass(slots=True)
    class DummyFeed:
        url: str

    class StubReader:
        def __init__(self) -> None:
            self._feeds = [
                DummyFeed(url="https://old.example.com/rss/a.xml"),
            ]
            self.change_calls: list[tuple[str, str]] = []

        def get_tag(
            self,
            resource: str | tuple[()] | DummyFeed,
            key: str,
            default: TestTagValue = None,
        ) -> TestTagValue:
            if resource == () and key == "webhooks":
                return [{"name": webhook_name, "url": webhook_url}]
            if key == "webhook" and isinstance(resource, str):
                return webhook_url
            return default

        def get_feeds(self) -> list[DummyFeed]:
            return self._feeds

        def change_feed_url(self, old_url: str, new_url: str) -> None:
            self.change_calls.append((old_url, new_url))

        def update_feed(self, _feed_url: str) -> None:
            return

        def get_entries(self, **_kwargs: TestKwargValue) -> list[Entry]:
            return []

        def set_entry_read(self, _entry: Entry, _value: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
            return

    stub_reader = StubReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub_reader
    no_redirect_client = TestClient(app, follow_redirects=False)

    try:
        with patch(
            "discord_rss_bot.main.resolve_final_feed_url",
            return_value=("https://new.example.com/rss/a.xml", "HTTP 404"),
        ):
            response: Response = no_redirect_client.post(
                url="/bulk_change_feed_urls",
                data={
                    "webhook_url": webhook_url,
                    "replace_from": "old.example.com",
                    "replace_to": "new.example.com",
                    "resolve_urls": "true",
                    "force_update": "true",
                },
            )

        assert response.status_code == 303, f"Expected redirect, got {response.status_code}: {response.text}"
        assert stub_reader.change_calls == [
            (
                "https://old.example.com/rss/a.xml",
                "https://new.example.com/rss/a.xml",
            ),
        ]
        location = response.headers.get("location", "")
        assert "Updated%201%20feed%20URL%28s%29" in location
        assert "Failed%200" in location
    finally:
        app.dependency_overrides = {}


def test_reader_dependency_override_is_used() -> None:
    """Reader should be injectable and overridable via FastAPI dependency overrides."""

    class StubReader:
        def get_tag(self, _resource: str, _key: str, default: str | None = None) -> str | None:
            """Stub get_tag that always returns the default value.

            Args:
                _resource: Ignored.
                _key: Ignored.
                default: The value to return.

            Returns:
                The default value, simulating a missing tag.
            """
            return default

    app.dependency_overrides[get_reader_dependency] = StubReader
    try:
        response: Response = client.get(url="/add")
        assert response.status_code == 200, f"Expected /add to render with overridden reader: {response.text}"
    finally:
        app.dependency_overrides = {}


# ---------------------------------------------------------------------------
# Tests for OPML import / export
# ---------------------------------------------------------------------------


def test_export_opml_returns_opml_content() -> None:
    """GET /export_opml should return an OPML XML file."""
    reader: Reader = get_reader_dependency()
    with contextlib.suppress(Exception):
        reader.add_feed(feed_url)

    response: Response = client.get("/export_opml")
    assert response.status_code == 200, f"/export_opml failed: {response.text}"
    assert response.headers["content-type"] == "application/xml"
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert response.headers["content-disposition"].startswith("attachment")
    assert ".opml" in response.headers["content-disposition"]
    assert b"<opml" in response.content
    assert b"<body>" in response.content
    assert feed_url.encode() in response.content or b"lovinator.space" in response.content


def test_export_opml_filename_format() -> None:
    """The exported OPML filename should match the expected pattern."""
    response: Response = client.get("/export_opml")
    assert response.status_code == 200
    disposition: str = response.headers["content-disposition"]
    assert "reader-feeds-" in disposition
    assert ".opml" in disposition


def test_import_opml_rejects_non_opml_extension() -> None:
    """POST /import_opml with a non-.opml file should redirect with an error."""
    response: Response = client.post(
        url="/import_opml",
        files={"file": ("feeds.txt", b"not opml", "text/plain")},
        follow_redirects=False,
    )
    assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}"
    assert ".opml" in response.headers.get("location", "").lower()


def test_import_opml_parses_opml_and_shows_feeds() -> None:
    """POST /import_opml should parse feeds from OPML and render the preview form."""
    opml_content: bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="1.0">
  <head><title>test</title></head>
  <body>
    <outline type="rss" xmlUrl="https://example.com/feed.xml" title="Example Feed"/>
  </body>
</opml>
"""

    response: Response = client.post(
        url="/import_opml",
        files={"file": ("feeds.opml", opml_content, "application/xml")},
        follow_redirects=False,
    )

    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
    assert "https://example.com/feed.xml" in response.text
    assert 'action="/import_opml_confirm"' in response.text


def test_import_opml_handles_parse_error() -> None:
    """POST /import_opml with invalid XML should redirect with an error."""
    response: Response = client.post(
        url="/import_opml",
        files={"file": ("bad.opml", b"not valid opml", "application/xml")},
        follow_redirects=False,
    )

    assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
    location = response.headers.get("location", "")
    assert "Failed to parse OPML file" in urllib.parse.unquote(location)


def test_export_opml_with_stub_reader() -> None:
    """GET /export_opml should work with a stub reader returning feed export."""

    @dataclass
    class FakeExport:
        content: bytes
        filename: str

    class StubExportReader:
        """Stub reader that returns a fake export."""

        def export_feeds(self) -> FakeExport:
            return FakeExport(
                content=(
                    b'<?xml version="1.0" encoding="UTF-8"?>'
                    b'<opml version="1.0"><head><title>reader feeds</title></head><body></body></opml>'
                ),
                filename="reader-feeds-2026-07-18-12-00-00.opml",
            )

        def get_tag(self, _resource: tuple[()], _key: str, default: TestTagValue = None) -> TestTagValue:
            return default

        def get_feeds(self) -> list:
            return []

    stub = StubExportReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        response: Response = client.get("/export_opml")
        assert response.status_code == 200, f"/export_opml with stub failed: {response.text}"
        assert response.headers["content-type"] == "application/xml"
        assert "attachment; filename=" in response.headers["content-disposition"]
        assert ".opml" in response.headers["content-disposition"]
    finally:
        app.dependency_overrides = {}


class StubImportConfirmReader:
    """Stub reader that records add_feed and set_tag calls for import confirm tests."""

    def __init__(self) -> None:
        """Initialize the stub with empty tracking lists."""
        self.added_urls: list[str] = []
        self.tags: dict[tuple[str, str], str] = {}

    def get_tag(self, _resource: tuple[()], _key: str, default: TestTagValue = None) -> TestTagValue:
        """Stub get_tag.

        Returns:
            The default value.
        """
        return default

    def get_feeds(self) -> list:
        """Stub get_feeds.

        Returns:
            An empty list.
        """
        return []

    def add_feed(self, feed_url: str) -> None:
        """Record the feed URL being added."""
        self.added_urls.append(feed_url)

    def set_tag(self, resource: str, key: str, value: str) -> None:
        """Record the tag being set."""
        self.tags[resource, key] = value


class StubImportConfirmReaderWithExisting:
    """Stub reader where some feeds already exist."""

    def __init__(self) -> None:
        """Initialize the stub with empty tracking lists."""
        self.added_urls: list[str] = []
        self.tags: dict[tuple[str, str], str] = {}

    def get_tag(self, _resource: tuple[()], _key: str, default: TestTagValue = None) -> TestTagValue:
        """Stub get_tag.

        Returns:
            The default value.
        """
        if _key == "webhooks":
            return [{"name": "Test Webhook", "url": "https://discord.com/api/webhooks/123/abc"}]
        return default

    def get_feeds(self) -> list:
        """Stub get_feeds - one feed already exists.

        Returns:
            A list with one existing feed.
        """
        return [type("FakeFeed", (), {"url": "https://example.com/existing.xml"})()]  # type: ignore[return-value]

    def add_feed(self, feed_url: str) -> None:
        """Record the feed URL being added.

        Raises:
            FeedExistsError: If the feed URL already exists.
        """
        if feed_url == "https://example.com/existing.xml":
            raise FeedExistsError(feed_url)
        self.added_urls.append(feed_url)

    def set_tag(self, resource: str, key: str, value: str) -> None:
        """Record the tag being set."""
        self.tags[resource, key] = value


def test_import_opml_confirm_imports_selected_feeds() -> None:
    """POST /import_opml_confirm should add each selected feed URL."""
    stub = StubImportConfirmReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/import_opml_confirm",
                data={"feed_urls": ["https://example.com/feed1.xml", "https://example.com/feed2.xml"]},
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.added_urls == ["https://example.com/feed1.xml", "https://example.com/feed2.xml"]
        location = response.headers.get("location", "")
        assert "Successfully imported 2 feeds" in urllib.parse.unquote(location)
    finally:
        app.dependency_overrides = {}


def test_import_opml_confirm_no_selection() -> None:
    """POST /import_opml_confirm with no selection should redirect with a message."""
    stub = StubImportConfirmReader()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        response: Response = client.post(
            url="/import_opml_confirm",
            data={},
            follow_redirects=False,
        )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        location = response.headers.get("location", "")
        assert "No feeds were selected" in urllib.parse.unquote(location)
        assert stub.added_urls == []
    finally:
        app.dependency_overrides = {}


def test_import_opml_confirm_updates_webhook_on_existing_feeds() -> None:
    """POST /import_opml_confirm should update webhook on feeds that already exist."""
    stub = StubImportConfirmReaderWithExisting()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/import_opml_confirm",
                data={
                    "feed_urls": ["https://example.com/existing.xml", "https://example.com/new.xml"],
                    "webhook_name": "Test Webhook",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.added_urls == ["https://example.com/new.xml"]
        # Existing feed should have its webhook updated
        assert (
            stub.tags.get(("https://example.com/existing.xml", "webhook")) == "https://discord.com/api/webhooks/123/abc"
        )
        # New feed should also get the webhook
        assert stub.tags.get(("https://example.com/new.xml", "webhook")) == "https://discord.com/api/webhooks/123/abc"
        location = response.headers.get("location", "")
        decoded = urllib.parse.unquote(location)
        assert "Successfully imported 1 feed" in decoded
        assert "Updated webhook for 1 existing feed" in decoded
    finally:
        app.dependency_overrides = {}


def _make_stub_reader_for_embed(
    *,
    stored_embed: str | None = None,
) -> MagicMock:
    """Create a stub reader that tracks embed tag writes.

    Args:
        stored_embed: JSON string to return from get_tag for the "embed" key,
            or None to return an empty string (simulating no saved embed).

    Returns:
        A MagicMock stub reader.
    """
    stub = MagicMock()
    # Simulate get_feed returning a feed-like object.
    stub.get_feed.return_value = SimpleNamespace(
        url=feed_url,
        title="Example Feed",
    )
    # Simulate get_tag for the "embed" key.
    embed_value: str = stored_embed if stored_embed is not None else ""
    stub.get_tag.return_value = embed_value
    return stub


def test_post_embed_saves_all_fields() -> None:
    """Saving a fully populated embed should persist every field."""
    stub = _make_stub_reader_for_embed()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/embed",
                data={
                    "feed_url": feed_url,
                    "title": "Custom Title",
                    "description": "Custom Description",
                    "color": "#ff0000",
                    "author_name": "Author Name",
                    "author_url": "https://example.com/author",
                    "author_icon_url": "https://example.com/author.png",
                    "image_url": "https://example.com/image.png",
                    "thumbnail_url": "https://example.com/thumb.png",
                    "footer_text": "Footer Text",
                    "footer_icon_url": "https://example.com/footer.png",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"

        # Verify set_tag was called with the correct serialized embed.
        stub.set_tag.assert_called_once()
        _feed_arg, key_arg, json_arg = stub.set_tag.call_args.args
        assert key_arg == "embed"

        saved: dict[str, str] = json.loads(json_arg)
        assert saved["title"] == "Custom Title"
        assert saved["description"] == "Custom Description"
        assert saved["color"] == "#ff0000"
        assert saved["author_name"] == "Author Name"
        assert saved["author_url"] == "https://example.com/author"
        assert saved["author_icon_url"] == "https://example.com/author.png"
        assert saved["image_url"] == "https://example.com/image.png"
        assert saved["thumbnail_url"] == "https://example.com/thumb.png"
        assert saved["footer_text"] == "Footer Text"
        assert saved["footer_icon_url"] == "https://example.com/footer.png"
    finally:
        app.dependency_overrides = {}


def test_post_embed_allows_clearing_description() -> None:
    """Clearing the description field (submitting "") should persist the empty string."""
    # Simulate an existing embed with a non-empty description.

    existing = json.dumps({
        "title": "",
        "description": "{{entry_text}}",
        "color": "#469ad9",
        "author_name": "{{entry_title}}",
        "author_url": "{{entry_link}}",
        "author_icon_url": "",
        "image_url": "{{image_1}}",
        "thumbnail_url": "",
        "footer_text": "",
        "footer_icon_url": "",
        "show_steam_game_icon_in_thumbnail": False,
    })
    stub = _make_stub_reader_for_embed(stored_embed=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/embed",
                data={
                    "feed_url": feed_url,
                    # User clears the description - submits empty string.
                    "description": "",
                    # All other fields re-submit their stored values
                    # (as the form template would pre-fill them).
                    "title": "",
                    "color": "#469ad9",
                    "author_name": "{{entry_title}}",
                    "author_url": "{{entry_link}}",
                    "author_icon_url": "",
                    "image_url": "{{image_1}}",
                    "thumbnail_url": "",
                    "footer_text": "",
                    "footer_icon_url": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        stub.set_tag.assert_called_once()
        _feed_arg, key_arg, json_arg = stub.set_tag.call_args.args
        assert key_arg == "embed"

        saved: dict[str, str] = json.loads(json_arg)
        # The description should be cleared to "".
        assert not saved["description"], f"Expected empty description, got {saved['description']!r}"
        # Other fields should retain their values.
        assert saved["author_name"] == "{{entry_title}}"
        assert saved["author_url"] == "{{entry_link}}"
        assert saved["image_url"] == "{{image_1}}"
        assert saved["color"] == "#469ad9"
    finally:
        app.dependency_overrides = {}


def test_post_embed_allows_clearing_all_fields() -> None:
    """Submitting all fields as empty strings should persist them all as empty."""
    existing = json.dumps({
        "title": "Old Title",
        "description": "Old Description",
        "color": "#469ad9",
        "author_name": "Old Author",
        "author_url": "https://old.example.com",
        "author_icon_url": "https://old.example.com/icon.png",
        "image_url": "https://old.example.com/img.png",
        "thumbnail_url": "https://old.example.com/thumb.png",
        "footer_text": "Old Footer",
        "footer_icon_url": "https://old.example.com/footer.png",
    })
    stub = _make_stub_reader_for_embed(stored_embed=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/embed",
                data={
                    "feed_url": feed_url,
                    "title": "",
                    "description": "",
                    "color": "",
                    "author_name": "",
                    "author_url": "",
                    "author_icon_url": "",
                    "image_url": "",
                    "thumbnail_url": "",
                    "footer_text": "",
                    "footer_icon_url": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        stub.set_tag.assert_called_once()
        _feed_arg, _key_arg, json_arg = stub.set_tag.call_args.args
        saved: dict[str, str] = json.loads(json_arg)

        assert not saved["title"]
        assert not saved["description"]
        assert not saved["color"]
        assert not saved["author_name"]
        assert not saved["author_url"]
        assert not saved["author_icon_url"]
        assert not saved["image_url"]
        assert not saved["thumbnail_url"]
        assert not saved["footer_text"]
        assert not saved["footer_icon_url"]
    finally:
        app.dependency_overrides = {}


def test_post_embed_untouched_fields_retain_values() -> None:
    """Changing only one field should leave all other fields unchanged."""
    existing = json.dumps({
        "title": "Keep Me",
        "description": "{{entry_text}}",
        "color": "#00ff00",
        "author_name": "Author",
        "author_url": "https://a.example.com",
        "author_icon_url": "",
        "image_url": "",
        "thumbnail_url": "",
        "footer_text": "Old Footer",
        "footer_icon_url": "",
    })
    stub = _make_stub_reader_for_embed(stored_embed=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/embed",
                data={
                    "feed_url": feed_url,
                    # Only change the title; all other fields re-submit
                    # their stored values (as the form pre-fills them).
                    "title": "New Title",
                    "description": "{{entry_text}}",
                    "color": "#00ff00",
                    "author_name": "Author",
                    "author_url": "https://a.example.com",
                    "author_icon_url": "",
                    "image_url": "",
                    "thumbnail_url": "",
                    "footer_text": "Old Footer",
                    "footer_icon_url": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        stub.set_tag.assert_called_once()
        _feed_arg, _key_arg, json_arg = stub.set_tag.call_args.args
        saved: dict[str, str] = json.loads(json_arg)

        # The title should be changed.
        assert saved["title"] == "New Title"
        # All other fields should remain unchanged.
        assert saved["description"] == "{{entry_text}}"
        assert saved["color"] == "#00ff00"
        assert saved["author_name"] == "Author"
        assert saved["author_url"] == "https://a.example.com"
        assert saved["footer_text"] == "Old Footer"
    finally:
        app.dependency_overrides = {}


def test_post_embed_saves_empty_description_when_no_prior_embed_exists() -> None:
    """Clearing description should work even when no embed was previously saved."""
    stub = _make_stub_reader_for_embed(stored_embed=None)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/embed",
                data={
                    "feed_url": feed_url,
                    # User only fills in a title, leaves description empty.
                    "title": "Just a Title",
                    "description": "",
                    "color": "#469ad9",
                    "author_name": "",
                    "author_url": "",
                    "author_icon_url": "",
                    "image_url": "",
                    "thumbnail_url": "",
                    "footer_text": "",
                    "footer_icon_url": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        stub.set_tag.assert_called_once()
        _feed_arg, _key_arg, json_arg = stub.set_tag.call_args.args

        saved: dict[str, str] = json.loads(json_arg)
        assert saved["title"] == "Just a Title"
        assert not saved["description"], f"Expected empty description, got {saved['description']!r}"
    finally:
        app.dependency_overrides = {}


def _make_stub_reader_for_custom(
    *,
    stored_custom_message: str = "",
) -> MagicMock:
    """Create a stub reader that tracks custom_message tag writes.

    Args:
        stored_custom_message: Value to return from get_tag for the
            "custom_message" key.

    Returns:
        A MagicMock stub reader.
    """
    stub = MagicMock()
    stub.get_feed.return_value = SimpleNamespace(
        url=feed_url,
        title="Example Feed",
    )

    def get_tag(resource: str | object, key: str, default: str = "") -> str:
        if key == "custom_message":
            return stored_custom_message
        return default

    stub.get_tag.side_effect = get_tag
    return stub


def test_post_set_custom_saves_message() -> None:
    """Saving a custom message should persist it."""
    stub = _make_stub_reader_for_custom()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": "Hello {{entry_title}}!",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 3
        # First two calls should be username/avatar
        assert stub.set_tag.call_args_list[0].args[1] == "message_username"
        assert stub.set_tag.call_args_list[1].args[1] == "message_avatar_url"
        # Third call should be custom_message
        assert stub.set_tag.call_args_list[2].args[1] == "custom_message"
        assert stub.set_tag.call_args_list[2].args[2] == "Hello {{entry_title}}!"
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_allows_clearing_message() -> None:
    """Clearing the custom message (submitting "") should persist the empty string."""
    stub = _make_stub_reader_for_custom(
        stored_custom_message="{{entry_title}}\n{{entry_link}}",
    )
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    # User clears the custom message.
                    "custom_message": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 3
        # First two calls should be username/avatar
        assert stub.set_tag.call_args_list[0].args[1] == "message_username"
        assert stub.set_tag.call_args_list[1].args[1] == "message_avatar_url"
        # Third call should be custom_message (empty, since it changed from stored)
        assert stub.set_tag.call_args_list[2].args[1] == "custom_message"
        assert not stub.set_tag.call_args_list[2].args[2], "Expected empty custom_message to be saved"
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_unchanged_message_does_not_write() -> None:
    """Submitting the same value should not trigger a set_tag call."""
    existing = "{{entry_title}}\n{{entry_link}}"
    stub = _make_stub_reader_for_custom(stored_custom_message=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": existing,
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        # Username/avatar are always stored (even if blank), so expect those calls but not for custom_message
        assert stub.set_tag.call_count == 2
        keys = [c.args[1] for c in stub.set_tag.call_args_list]
        assert keys == ["message_username", "message_avatar_url"]
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_clearing_from_default_message() -> None:
    """Clearing a message that matches the default should save "" not re-apply the default."""
    stub = _make_stub_reader_for_custom(
        stored_custom_message="{{entry_title}}\n{{entry_link}}",
    )
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 3
        # First two calls should be username/avatar
        assert stub.set_tag.call_args_list[0].args[1] == "message_username"
        assert stub.set_tag.call_args_list[1].args[1] == "message_avatar_url"
        # Third call should be custom_message (empty, since it changed from stored)
        assert stub.set_tag.call_args_list[2].args[1] == "custom_message"
        assert not stub.set_tag.call_args_list[2].args[2], "Expected empty string to be saved"
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_saves_username_and_avatar() -> None:
    """Saving a custom message with username and avatar should persist all fields."""
    stub = _make_stub_reader_for_custom()
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": "Hello {{entry_title}}!",
                    "message_username": "My Bot",
                    "message_avatar_url": "https://example.com/avatar.png",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 3
        keys = [c.args[1] for c in stub.set_tag.call_args_list]
        assert keys == ["message_username", "message_avatar_url", "custom_message"]
        assert stub.set_tag.call_args_list[0].args[2] == "My Bot"
        assert stub.set_tag.call_args_list[1].args[2] == "https://example.com/avatar.png"
        assert stub.set_tag.call_args_list[2].args[2] == "Hello {{entry_title}}!"
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_with_username_only() -> None:
    """Submitting with a username but no avatar should store the username."""
    existing = "{{entry_title}}\n{{entry_link}}"
    stub = _make_stub_reader_for_custom(stored_custom_message=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": existing,
                    "message_username": "New Name",
                    "message_avatar_url": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 2
        assert stub.set_tag.call_args_list[0].args[1] == "message_username"
        assert stub.set_tag.call_args_list[0].args[2] == "New Name"
        assert stub.set_tag.call_args_list[1].args[1] == "message_avatar_url"
        assert not stub.set_tag.call_args_list[1].args[2]
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_with_avatar_only() -> None:
    """Submitting with an avatar but no username should store the avatar."""
    existing = "{{entry_title}}\n{{entry_link}}"
    stub = _make_stub_reader_for_custom(stored_custom_message=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": existing,
                    "message_username": "",
                    "message_avatar_url": "https://example.com/icon.png",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 2
        assert stub.set_tag.call_args_list[0].args[1] == "message_username"
        assert not stub.set_tag.call_args_list[0].args[2]
        assert stub.set_tag.call_args_list[1].args[1] == "message_avatar_url"
        assert stub.set_tag.call_args_list[1].args[2] == "https://example.com/icon.png"
    finally:
        app.dependency_overrides = {}


def test_post_set_custom_clears_username_and_avatar() -> None:
    """Clearing both identity fields should store empty strings."""
    existing = "{{entry_title}}\n{{entry_link}}"
    stub = _make_stub_reader_for_custom(stored_custom_message=existing)
    app.dependency_overrides[get_reader_dependency] = lambda: stub

    try:
        with patch("discord_rss_bot.main.commit_state_change"):
            response: Response = client.post(
                url="/custom",
                data={
                    "feed_url": feed_url,
                    "custom_message": existing,
                    "message_username": "",
                    "message_avatar_url": "",
                },
                follow_redirects=False,
            )

        assert response.status_code == 303, f"Expected 303 redirect, got {response.status_code}: {response.text}"
        assert stub.set_tag.call_count == 2
        assert stub.set_tag.call_args_list[0].args[1] == "message_username"
        assert not stub.set_tag.call_args_list[0].args[2]
        assert stub.set_tag.call_args_list[1].args[1] == "message_avatar_url"
        assert not stub.set_tag.call_args_list[1].args[2]
    finally:
        app.dependency_overrides = {}


# ---------------------------------------------------------------------------
# Mass operations tests
# ---------------------------------------------------------------------------


class _StubFeedForMass:
    """Minimal feed stub for mass operations tests."""

    def __init__(self, url: str, title: str | None = None, updates_enabled: bool = True) -> None:  # ruff:ignore[boolean-positional-parameter-default, boolean-annotated-positional-parameter]
        self.url: str = url
        self.title: str | None = title
        self.updates_enabled: bool = updates_enabled
        self.last_exception: str | None = None


class _StubReaderForMass:
    """Stub reader with feeds grouped under a webhook, used by mass operations tests."""

    def __init__(
        self,
        feeds: list[_StubFeedForMass] | None = None,
        *,
        webhook_name: str = "",
        webhook_url: str = "",
        delete_fail: bool = False,
    ) -> None:
        self._feeds: list[_StubFeedForMass] = feeds or []
        self._webhook_name: str = webhook_name
        self._webhook_url: str = webhook_url
        self._delete_fail: bool = delete_fail
        self.set_tag_calls: list[tuple[str, str, object]] = []
        self.disabled_feeds: set[str] = set()
        self.enabled_feeds: set[str] = set()
        self.updated_feeds: list[str] = []

    def get_feeds(self) -> list[_StubFeedForMass]:
        """Return the list of feeds."""
        return self._feeds

    def get_tag(self, resource: tuple[()] | str, key: str, default: TestTagValue = None) -> TestTagValue:  # ruff:ignore[too-many-return-statements]
        """Return stored tag values."""
        if resource == () and key == "webhooks":
            if self._webhook_name:
                return [{"name": self._webhook_name, "url": self._webhook_url}]
            return []
        if resource == () and key == "delivery_mode":
            return "embed"
        if resource == () and key == "webhook_text_length_limit":
            return 4000
        if resource == () and key == "screenshot_layout":
            return "desktop"
        if isinstance(resource, str) and key == "webhook":
            return self._webhook_url
        return default

    def set_tag(self, resource: str, key: str, value: JSON) -> None:
        """Record tag set calls."""
        self.set_tag_calls.append((resource, key, value))

    def update_search(self) -> None:
        """No-op search index update."""

    def delete_feed(self, url: str) -> None:
        """Delete a feed by URL.

        Raises:
            RuntimeError: If delete_fail was set in the constructor.
        """
        if self._delete_fail:
            msg = "Delete failed"
            raise RuntimeError(msg)
        self._feeds = [f for f in self._feeds if f.url != url]

    def get_feed(self, url: str) -> _StubFeedForMass:
        """Get a feed by URL.

        Returns:
            The matching feed.

        Raises:
            FeedNotFoundError: If no feed matches the URL.
        """
        for feed in self._feeds:
            if feed.url == url:
                return feed
        raise FeedNotFoundError(url)

    def disable_feed_updates(self, url: str) -> None:
        """Disable updates for a feed."""
        self.disabled_feeds.add(url)
        self.enabled_feeds.discard(url)

    def enable_feed_updates(self, url: str) -> None:
        """Enable updates for a feed."""
        self.enabled_feeds.add(url)
        self.disabled_feeds.discard(url)

    def add_feed(self, url: str) -> None:
        """Add a feed to the stub."""
        self._feeds.append(_StubFeedForMass(url=url))

    def update_feed(self, url: str) -> None:
        """Record feed updates triggered by interval changes."""
        self.updated_feeds.append(url)


MASS_FEED_1_URL: str = "https://example.com/feed1.xml"
MASS_FEED_2_URL: str = "https://example.com/feed2.xml"
MASS_WEBHOOK_NAME: str = "Mass test webhook"
MASS_WEBHOOK_URL: str = "https://discord.com/api/webhooks/mass/abc"


@pytest.fixture
def mass_stub_reader() -> _StubReaderForMass:
    """Create a stub reader with feeds for mass operations tests.

    Returns:
        A configured stub reader instance.
    """
    return _StubReaderForMass(
        feeds=[
            _StubFeedForMass(url=MASS_FEED_1_URL, title="Feed One"),
            _StubFeedForMass(url=MASS_FEED_2_URL, title="Feed Two", updates_enabled=False),
        ],
        webhook_name=MASS_WEBHOOK_NAME,
        webhook_url=MASS_WEBHOOK_URL,
    )


class TestMassPage:
    """Tests for the mass operations page."""

    def test_mass_page_loads(self, mass_stub_reader: _StubReaderForMass) -> None:
        """GET /mass should render all three tabs."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.get("/mass")
            assert response.status_code == 200
            assert "Mass Create" in response.text
            assert "Mass Delete" in response.text
            assert "Mass Modify" in response.text
        finally:
            app.dependency_overrides = {}

    def test_mass_page_shows_feeds_when_webhook_exists(self, mass_stub_reader: _StubReaderForMass) -> None:
        """GET /mass should list feeds grouped by webhook."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.get("/mass")
            assert response.status_code == 200
            assert MASS_WEBHOOK_NAME in response.text
            assert "Feed One" in response.text
            assert "Feed Two" in response.text
        finally:
            app.dependency_overrides = {}

    def test_mass_page_no_feeds_shows_empty_state(self) -> None:
        """GET /mass with no feeds should show 'No feeds found'."""
        stub = _StubReaderForMass(webhook_name=MASS_WEBHOOK_NAME, webhook_url=MASS_WEBHOOK_URL)
        app.dependency_overrides[get_reader_dependency] = lambda: stub
        try:
            response: Response = client.get("/mass")
            assert response.status_code == 200
            assert "No feeds found" in response.text
        finally:
            app.dependency_overrides = {}

    def test_mass_page_defaults_to_create_tab(self, mass_stub_reader: _StubReaderForMass) -> None:
        """GET /mass without active_tab should default to create tab."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.get("/mass")
            assert response.status_code == 200
            assert 'id="create-tab"' in response.text
            assert 'aria-selected="true"' in response.text
        finally:
            app.dependency_overrides = {}

    def test_mass_page_respects_active_tab_param(self, mass_stub_reader: _StubReaderForMass) -> None:
        """GET /mass?active_tab=delete should show delete tab active."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.get("/mass?active_tab=delete")
            assert response.status_code == 200
            assert "Delete multiple feeds" in response.text
        finally:
            app.dependency_overrides = {}

    def test_mass_page_shows_webhooks_in_create_form(self, mass_stub_reader: _StubReaderForMass) -> None:
        """The mass create tab should list webhooks in the dropdown."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.get("/mass")
            assert response.status_code == 200
            assert MASS_WEBHOOK_NAME in response.text
            assert "Create all feeds" in response.text
        finally:
            app.dependency_overrides = {}


class TestMassDelete:
    """Tests for POST /mass/delete."""

    def test_delete_selected_feeds(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/delete with feed URLs should delete them."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/delete",
                    data={"feed_urls": [MASS_FEED_1_URL, MASS_FEED_2_URL]},
                )
            assert response.status_code == 200
            assert "Deleted 2 feed(s)" in response.text
        finally:
            app.dependency_overrides = {}

    def test_delete_no_selection(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/delete with no feed URLs should not crash."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.post("/mass/delete")
            assert response.status_code == 200
            assert "Deleted 0 feed(s)" in response.text
        finally:
            app.dependency_overrides = {}

    def test_delete_feed_error_does_not_crash(self) -> None:
        """POST /mass/delete should handle reader errors gracefully."""
        stub = _StubReaderForMass(
            feeds=[_StubFeedForMass(url=MASS_FEED_1_URL)],
            delete_fail=True,
        )
        app.dependency_overrides[get_reader_dependency] = lambda: stub
        try:
            response: Response = client.post("/mass/delete", data={"feed_urls": [MASS_FEED_1_URL]})
            assert response.status_code == 200
            assert "0 deleted, 1 failed" in response.text
        finally:
            app.dependency_overrides = {}


class TestMassModify:
    """Tests for POST /mass/modify."""

    def test_modify_pause_feed(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with pause action should disable feed updates."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/modify",
                    data={
                        "feed_urls": [MASS_FEED_1_URL],
                        "modify_action": "pause",
                        "modify_value": "",
                    },
                )
            assert response.status_code == 200
            assert MASS_FEED_1_URL in response.text
            assert "Modified 1 feed(s)" in response.text
            assert MASS_FEED_1_URL in mass_stub_reader.disabled_feeds
        finally:
            app.dependency_overrides = {}

    def test_modify_unpause_feed(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with unpause action should enable feed updates."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/modify",
                    data={
                        "feed_urls": [MASS_FEED_2_URL],
                        "modify_action": "unpause",
                        "modify_value": "",
                    },
                )
            assert response.status_code == 200
            assert "Modified 1 feed(s)" in response.text
            assert MASS_FEED_2_URL in mass_stub_reader.enabled_feeds
        finally:
            app.dependency_overrides = {}

    def test_modify_nonexistent_feed(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify for a non-existent feed should report error."""
        nonexistent = "https://example.com/nonexistent.xml"
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.post(
                "/mass/modify",
                data={
                    "feed_urls": [nonexistent],
                    "modify_action": "pause",
                    "modify_value": "",
                },
            )
            assert response.status_code == 200
            assert "0 modified, 1 failed" in response.text
            assert "Feed not found" in response.text
        finally:
            app.dependency_overrides = {}

    def test_modify_unknown_action(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with an unknown action should report error."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.post(
                "/mass/modify",
                data={
                    "feed_urls": [MASS_FEED_1_URL],
                    "modify_action": "nonexistent_action",
                    "modify_value": "",
                },
            )
            assert response.status_code == 200
            assert "0 modified, 1 failed" in response.text
            assert "Unknown action" in response.text
        finally:
            app.dependency_overrides = {}

    def test_modify_change_webhook_updates_tag(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with change_webhook should call set_tag with the new webhook URL."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/modify",
                    data={
                        "feed_urls": [MASS_FEED_1_URL],
                        "modify_action": "change_webhook",
                        "modify_value": MASS_WEBHOOK_NAME,
                    },
                )
            assert response.status_code == 200
            assert "Modified 1 feed(s)" in response.text
            # Check that set_tag was called with the webhook tag
            webhook_calls = [c for c in mass_stub_reader.set_tag_calls if c[1] == "webhook"]
            assert len(webhook_calls) == 1
            assert webhook_calls[0][2] == MASS_WEBHOOK_URL
        finally:
            app.dependency_overrides = {}

    def test_modify_unknown_webhook_reports_error(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with a non-existent webhook name should report error."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.post(
                "/mass/modify",
                data={
                    "feed_urls": [MASS_FEED_1_URL],
                    "modify_action": "change_webhook",
                    "modify_value": "Nonexistent Hook",
                },
            )
            assert response.status_code == 200
            assert "0 modified, 1 failed" in response.text
            assert "not found" in response.text
        finally:
            app.dependency_overrides = {}

    def test_modify_delivery_mode_embed(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with delivery_mode=embed should set delivery_mode and should_send_embed."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/modify",
                    data={
                        "feed_urls": [MASS_FEED_1_URL],
                        "modify_action": "delivery_mode",
                        "modify_value": "embed",
                    },
                )
            assert response.status_code == 200
            assert "Modified 1 feed(s)" in response.text
            delivery_calls = [c for c in mass_stub_reader.set_tag_calls if c[1] == "delivery_mode"]
            embed_calls = [c for c in mass_stub_reader.set_tag_calls if c[1] == "should_send_embed"]
            assert len(delivery_calls) == 1
            assert delivery_calls[0][2] == "embed"
            assert len(embed_calls) == 1
            assert embed_calls[0][2] is True
        finally:
            app.dependency_overrides = {}

    def test_modify_delivery_mode_text(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with delivery_mode=text should set should_send_embed to False."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/modify",
                    data={
                        "feed_urls": [MASS_FEED_1_URL],
                        "modify_action": "delivery_mode",
                        "modify_value": "text",
                    },
                )
            assert response.status_code == 200
            assert "Modified 1 feed(s)" in response.text
            embed_calls = [c for c in mass_stub_reader.set_tag_calls if c[1] == "should_send_embed"]
            assert len(embed_calls) == 1
            assert embed_calls[0][2] is False
        finally:
            app.dependency_overrides = {}

    def test_modify_update_interval(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with update_interval should store the interval."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/mass/modify",
                    data={
                        "feed_urls": [MASS_FEED_1_URL],
                        "modify_action": "update_interval",
                        "modify_value": "30",
                    },
                )
            assert response.status_code == 200
            assert "Modified 1 feed(s)" in response.text
            update_calls = [c for c in mass_stub_reader.set_tag_calls if c[1] == ".reader.update"]
            assert len(update_calls) == 1
            assert update_calls[0][2] == {"interval": 30}
            assert mass_stub_reader.updated_feeds == [MASS_FEED_1_URL]
        finally:
            app.dependency_overrides = {}

    def test_modify_update_interval_invalid(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with non-numeric update_interval should report error."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.post(
                "/mass/modify",
                data={
                    "feed_urls": [MASS_FEED_1_URL],
                    "modify_action": "update_interval",
                    "modify_value": "not-a-number",
                },
            )
            assert response.status_code == 200
            assert "0 modified, 1 failed" in response.text
        finally:
            app.dependency_overrides = {}

    def test_modify_no_selection(self, mass_stub_reader: _StubReaderForMass) -> None:
        """POST /mass/modify with no feed URLs should not crash."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            response: Response = client.post(
                "/mass/modify",
                data={"modify_action": "pause", "modify_value": ""},
            )
            assert response.status_code == 200
            assert "Modified 0 feed(s)" in response.text
        finally:
            app.dependency_overrides = {}


class TestGlobalUpdateInterval:
    """Tests for POST /set_global_update_interval."""

    def test_global_update_interval_refreshes_existing_feeds(self, mass_stub_reader: _StubReaderForMass) -> None:
        """Changing the global interval should force-update feeds so update_after is recalculated."""
        app.dependency_overrides[get_reader_dependency] = lambda: mass_stub_reader
        try:
            with patch("discord_rss_bot.main.commit_state_change"):
                response: Response = client.post(
                    "/set_global_update_interval",
                    data={"interval_minutes": "1"},
                    follow_redirects=False,
                )
            assert response.status_code == 303
            assert mass_stub_reader.set_tag_calls == [((), ".reader.update", {"interval": 1})]
            assert mass_stub_reader.updated_feeds == [MASS_FEED_1_URL, MASS_FEED_2_URL]
        finally:
            app.dependency_overrides = {}


class TestMassCreate:
    """Tests for POST /mass/create."""

    def test_create_rejects_missing_webhook(self) -> None:
        """POST /mass/create without a valid webhook should return 404."""
        stub = _StubReaderForMass()
        app.dependency_overrides[get_reader_dependency] = lambda: stub
        try:
            response: Response = client.post(
                "/mass/create",
                data={
                    "feed_urls": "https://example.com/feed.xml",
                    "webhook_dropdown": "nonexistent",
                },
            )
            assert response.status_code == 404
            assert "Webhook not found" in response.text
        finally:
            app.dependency_overrides = {}

    def test_create_single_url(self) -> None:
        """POST /mass/create with a single URL should attempt to create it."""
        stub = _StubReaderForMass(webhook_name=MASS_WEBHOOK_NAME, webhook_url=MASS_WEBHOOK_URL)
        app.dependency_overrides[get_reader_dependency] = lambda: stub
        try:
            with (
                patch("discord_rss_bot.main._update_and_mark_read") as mock_update,
                patch("discord_rss_bot.main.commit_state_change"),
            ):
                mock_update.return_value = ("https://example.com/new-feed.xml", True, "")
                response: Response = client.post(
                    "/mass/create",
                    data={
                        "feed_urls": "https://example.com/new-feed.xml",
                        "webhook_dropdown": MASS_WEBHOOK_NAME,
                    },
                )
            assert response.status_code == 200
        finally:
            app.dependency_overrides = {}

    def test_create_multiple_urls(self) -> None:
        """POST /mass/create with multiple URLs should attempt to create them."""
        stub = _StubReaderForMass(webhook_name=MASS_WEBHOOK_NAME, webhook_url=MASS_WEBHOOK_URL)
        app.dependency_overrides[get_reader_dependency] = lambda: stub
        try:
            with (
                patch("discord_rss_bot.main._update_and_mark_read") as mock_update,
                patch("discord_rss_bot.main.commit_state_change"),
            ):
                mock_update.side_effect = [
                    ("https://example.com/feed1.xml", True, ""),
                    ("https://example.com/feed2.xml", True, ""),
                ]
                response: Response = client.post(
                    "/mass/create",
                    data={
                        "feed_urls": "https://example.com/feed1.xml\nhttps://example.com/feed2.xml",
                        "webhook_dropdown": MASS_WEBHOOK_NAME,
                    },
                )
            assert response.status_code == 200
        finally:
            app.dependency_overrides = {}


class TestMassNav:
    """Tests for the mass operations navigation link."""

    def test_mass_link_in_navbar(self) -> None:
        """The navbar should contain a link to the mass operations page when usable."""
        reader: Reader = get_reader_dependency()
        reader.set_tag((), "webhooks", [{"name": "Mass nav hook", "url": webhook_url}])
        try:
            response: Response = client.get("/")
            assert response.status_code == 200
            assert "/mass" in response.text, f"Expected /mass link in navbar: {response.text}"
        finally:
            reader.set_tag((), "webhooks", [])

    def test_mass_link_hidden_without_feeds_or_webhooks(self) -> None:
        """Mass operations should be hidden when there are no feeds or webhooks."""
        reader: Reader = get_reader_dependency()
        reader.set_tag((), "webhooks", [])
        template_globals = cast("dict[str, Any]", main_module.templates.env.globals)
        old_has_feeds = template_globals["has_feeds"]
        old_has_webhooks = template_globals["has_webhooks"]
        template_globals["has_feeds"] = lambda: False
        template_globals["has_webhooks"] = lambda: False
        try:
            response: Response = client.get("/")
            assert response.status_code == 200
            assert 'href="/mass"' not in response.text
        finally:
            template_globals["has_feeds"] = old_has_feeds
            template_globals["has_webhooks"] = old_has_webhooks
