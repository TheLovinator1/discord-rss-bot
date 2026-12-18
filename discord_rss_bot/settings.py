from __future__ import annotations

import datetime as dt
import logging
import os
import typing
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

import reader._update as reader_update  # ruff:ignore[import-private-name]
from platformdirs import user_data_dir
from reader import Reader
from reader import make_reader
from reader._types import FeedFilter  # ruff:ignore[import-private-name]

if typing.TYPE_CHECKING:
    from reader.types import JSON

logger: logging.Logger = logging.getLogger(__name__)

data_dir: str = os.getenv("DISCORD_RSS_BOT_DATA_DIR", "").strip() or user_data_dir(
    appname="discord_rss_bot",
    appauthor="TheLovinator",
    roaming=True,
    ensure_exists=True,
)

#: Directory where user-supplied Python extension plugins live.
#: Override with the ``EXTENSIONS_DIR`` environment variable.
extensions_dir: str = os.getenv("EXTENSIONS_DIR", "").strip() or str(Path.cwd() / "extensions")


# TODO(TheLovinator): Add default things to the database and make the edible.
default_custom_message: JSON | str = "{{entry_title}}\n{{entry_link}}"
default_custom_embed: dict[str, str] = {
    "description": "{{entry_text}}",
    "author_name": "{{entry_title}}",
    "author_url": "{{entry_link}}",
    "image_url": "{{image_1}}",
    "color": "#469ad9",
}


def has_plugin(plugin_name: str) -> bool:
    """Return whether the installed reader version provides a built-in plugin.

    We started using .autodiscover, but that is from Reader version 3.25.
    """
    try:
        return find_spec(f"reader.plugins.{plugin_name.removeprefix('.')}") is not None
    except ModuleNotFoundError:
        return False


def _disable_freshness_heuristic() -> None:
    """Prevent reader from delaying unchanged feeds past the configured interval.

    reader applies RFC 9111 heuristic freshness using the time since the feed
    last changed, which can set ``update_after`` hours ahead even when the
    configured update interval is one minute.
    """
    reader_update.MAX_UPDATE_AFTER_HEURISTIC = dt.timedelta(0)


def _get_effective_interval_minutes(reader: Reader, feed_url: str) -> int:
    """Return the configured update interval for a feed, clamped to at least one minute."""
    interval: int = 60

    global_config = reader.get_tag((), ".reader.update", None)
    if isinstance(global_config, dict):
        global_interval = global_config.get("interval")
        if isinstance(global_interval, int):
            interval = global_interval

    feed_config = reader.get_tag(feed_url, ".reader.update", None)
    if isinstance(feed_config, dict):
        feed_interval = feed_config.get("interval")
        if isinstance(feed_interval, int):
            interval = feed_interval

    return max(interval, 1)


def _reset_stale_freshness_delays(reader: Reader) -> None:
    """Make feeds with heuristic-delayed schedules due again after disabling the heuristic."""
    now: dt.datetime = dt.datetime.now(tz=dt.UTC)
    storage = typing.cast("typing.Any", reader._storage)  # ruff: ignore[private-member-access]
    try:
        feeds_for_update = list(storage.get_feeds_for_update(FeedFilter()))
    except Exception:
        logger.exception("Failed to inspect feed schedules")
        return

    for feed in feeds_for_update:
        if not feed.update_after or feed.update_after <= now or feed.last_exception:
            continue

        interval_minutes: int = _get_effective_interval_minutes(reader, feed.url)
        if feed.update_after <= now + dt.timedelta(minutes=interval_minutes):
            continue

        # Respect explicit HTTP cache hints from the last update.
        last_update = feed.update_history[-1] if feed.update_history else None
        if last_update and last_update.metadata and last_update.metadata.update_after is not None:
            continue

        try:
            storage.update_feed_dict(
                {
                    "url": feed.url,
                    "update_after": now.replace(tzinfo=None).isoformat(" "),
                },
            )
            logger.info("Reset heuristic update delay for feed: %s", feed.url)
        except Exception:
            logger.exception("Failed to reset heuristic update delay for feed: %s", feed.url)


def make_app_reader(db_location: Path) -> Reader:
    """Create a reader with plugins supported by the installed reader version.

    Returns:
        The configured reader.
    """
    _disable_freshness_heuristic()

    plugins_we_want = (".ua_fallback", ".autodiscover")
    plugins: list[str] = [name for name in plugins_we_want if has_plugin(name)]

    if plugins:
        return make_reader(url=str(db_location), plugins=plugins)
    return make_reader(url=str(db_location))


@lru_cache(maxsize=1)
def get_reader(custom_location: Path | None = None) -> Reader:
    """Get the reader.

    Args:
        custom_location: The location of the database file.

    Returns:
        The reader.
    """
    db_location: Path = custom_location or Path(data_dir) / "db.sqlite"
    reader: Reader = make_app_reader(db_location)

    # https://reader.readthedocs.io/en/latest/api.html#reader.types.UpdateConfig
    # Set the default update interval to 15 minutes if not already configured
    # Users can change this via the Settings page or per-feed in the feed page
    if reader.get_tag((), ".reader.update", None) is None:
        # Set default
        reader.set_tag((), ".reader.update", {"interval": 15})

    # Set the default screenshot layout to desktop if not already configured.
    if reader.get_tag((), "screenshot_layout", None) is None:
        reader.set_tag((), "screenshot_layout", "desktop")  # pyright: ignore[reportArgumentType]

    # Set the default delivery mode for new feeds to embed if not already configured.
    if reader.get_tag((), "delivery_mode", None) is None:
        reader.set_tag((), "delivery_mode", "embed")  # pyright: ignore[reportArgumentType]

    # Set the default webhook text length limit for new feeds if not already configured.
    if reader.get_tag((), "webhook_text_length_limit", None) is None:
        reader.set_tag((), "webhook_text_length_limit", 4000)  # pyright: ignore[reportArgumentType]

    _reset_stale_freshness_delays(reader)

    return reader
