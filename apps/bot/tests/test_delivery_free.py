"""Free-channel send: every fire Mon-Thu GMT, none Fri-Sun, with an optional Discord cross-post."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from kalchas_bot.delivery import _try_send_free_fire
from kalchas_bot.free_channel import free_day

THU = datetime(2026, 12, 3, 23, 30, tzinfo=UTC)
FRI = datetime(2026, 12, 4, 0, 30, tzinfo=UTC)
SUN = datetime(2026, 12, 6, 23, 59, tzinfo=UTC)
MON = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)

DISCORD_SETTINGS = {
    "free_channel_id": "999",
    "paid_channel_id": "111",
    "free_enabled": True,
    "paid_enabled": True,
}


class _Acquire:
    def __init__(self, conn: object) -> None:
        self.conn = conn

    async def __aenter__(self) -> object:
        return self.conn

    async def __aexit__(self, *args: object) -> bool:
        return False


class FakePool:
    def __init__(self, conn: object | None = None) -> None:
        self.conn = conn or object()

    def acquire(self) -> _Acquire:
        return _Acquire(self.conn)


async def _run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    now: datetime = THU,
    discord_bot_token: str | None = None,
) -> tuple[tuple[int | None, int | None] | None, list[int], list[str], AsyncMock]:
    sent: list[int] = []
    discord_posts: list[str] = []

    async def fake_send(*_args: object, **_kwargs: object) -> int:
        sent.append(1)
        return 99

    async def fake_discord_send(token: str, channel_id: str, **_kwargs: object) -> int:
        discord_posts.append(channel_id)
        return 55

    mark_free = AsyncMock()
    monkeypatch.setattr("kalchas_bot.delivery._send_alert", fake_send)
    monkeypatch.setattr("kalchas_bot.delivery.send_discord_message", fake_discord_send)
    monkeypatch.setattr("kalchas_db.alerts.mark_free_sent", mark_free)
    monkeypatch.setattr("kalchas_db.alerts.mark_discord_free_sent", AsyncMock())
    result = await _try_send_free_fire(
        bot=object(),  # type: ignore[arg-type]
        pool=FakePool(),
        alert_id=1,
        free_chat_id="-100",
        photo_bytes=None,
        caption="c",
        fallback="f",
        discord_bot_token=discord_bot_token,
        discord_settings=DISCORD_SETTINGS,
        now=now,
    )
    return result, sent, discord_posts, mark_free


@pytest.mark.asyncio
async def test_every_fire_posts_free(monkeypatch: pytest.MonkeyPatch) -> None:
    result, sent, discord_posts, mark_free = await _run(monkeypatch, discord_bot_token="tok")
    assert result == (99, 55)
    assert sent == [1]
    assert discord_posts == ["999"]
    mark_free.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_discord_token_skips_cross_post(monkeypatch: pytest.MonkeyPatch) -> None:
    result, sent, discord_posts, _ = await _run(monkeypatch)
    assert result == (99, None)
    assert sent == [1]
    assert discord_posts == []


@pytest.mark.asyncio
async def test_friday_to_sunday_stay_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    result, sent, discord_posts, mark_free = await _run(
        monkeypatch, now=FRI, discord_bot_token="tok"
    )
    assert result is None
    assert sent == []
    assert discord_posts == []
    mark_free.assert_not_awaited()


def test_free_days_are_monday_to_thursday_gmt() -> None:
    assert free_day(THU) is True
    assert free_day(FRI) is False
    assert free_day(SUN) is False
    assert free_day(MON) is True
    # 8pm Thursday in New York is already Friday in GMT.
    new_york = timezone(timedelta(hours=-5))
    assert free_day(datetime(2026, 12, 3, 20, 0, tzinfo=new_york)) is False
