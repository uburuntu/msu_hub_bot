"""Bot-specific time budgets and board preferences for the api2ch client."""

import asyncio
from contextlib import suppress

from api2ch import Api2chAsync, Api2chError, Post, ThreadLink, ThreadSummary, parse_link

from msu_hub_bot.caching import cached_async

__all__ = ["Api2chAsync", "Api2chError", "Post", "ThreadLink", "create_client", "parse_link", "read_post", "subject", "top_threads"]

API_BASE = "https://2ch.hk"
_TIMEOUT = 12


def create_client() -> Api2chAsync:
    return Api2chAsync(base_url=API_BASE, timeout=_TIMEOUT)


async def top_threads(client: Api2chAsync, board: str, count: int) -> list[ThreadSummary]:
    async with asyncio.timeout(_TIMEOUT):
        return (await client.threads(board)).sorted_by_views()[:count]


async def read_post(client: Api2chAsync, link: ThreadLink) -> Post:
    async with asyncio.timeout(_TIMEOUT):
        return await client.resolve_post(link)


@cached_async(ttl=3600)
async def _subject_boards(client: Api2chAsync) -> set[str]:
    async with asyncio.timeout(5):
        return {board.id for board in await client.boards() if board.enable_subject}


async def subject(client: Api2chAsync, post: Post) -> str:
    """Mobile posts omit board settings. A missing directory only hides the title."""
    if title := post.header.strip():
        with suppress(Api2chError, TimeoutError):
            if post.board in await _subject_boards(client):
                return title
    return ""
