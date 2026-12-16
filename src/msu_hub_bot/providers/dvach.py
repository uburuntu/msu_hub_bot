"""The bot reads one mirror regardless of the host in an incoming thread link."""

import asyncio
import re
from urllib.parse import urlsplit

import api2ch
from api2ch import Api2chAsync as Api2chAsync
from api2ch import Api2chError as Api2chError
from api2ch import FileType as FileType
from api2ch import Post as Post
from api2ch import ResponseThread as ResponseThread

API_BASE = "https://2ch.hk"
_LEGACY_MIRRORS = {"2ch.pm", "2ch.re", "2ch.tf", "2ch.wf", "2ch.yt", "2-ch.so"}
_TIMEOUT = 12


def create_client() -> Api2chAsync:
    return Api2chAsync(base_url=API_BASE, timeout=_TIMEOUT)


def parse_url(url: str) -> tuple[bool, str, int]:
    """Accept v2 links and buttons already posted by the old bot."""
    try:
        parts = urlsplit(url)
        if parts.username is not None or parts.port is not None or parts.scheme not in {"http", "https"}:
            return False, "", 0
        if parts.hostname in _LEGACY_MIRRORS:
            url = API_BASE + parts.path
        return api2ch.parse_url(url)
    except ValueError:
        return False, "", 0


async def top_threads(client: Api2chAsync, board: str, count: int) -> list[api2ch.ThreadSummary]:
    # The listing is authoritative. A separate board directory can go stale.
    if not re.fullmatch("[a-z0-9_]+", board):
        raise Api2chError("Invalid board")
    async with asyncio.timeout(_TIMEOUT):
        listing = await client.threads(board)
    if listing.board != board:
        raise Api2chError("Unexpected board")
    return listing.sorted_by_views()[:count]


async def read_thread(client: Api2chAsync, board: str, number: int) -> ResponseThread:
    async with asyncio.timeout(_TIMEOUT):
        thread = await client.thread(board, number)
    if thread.board.id != board or thread.current_thread != number or not thread.posts or thread.posts[0].num != number:
        raise Api2chError("Missing or mismatched thread")
    if not thread.posts[0].is_op or any(post.board != board or post.parent_id != number for post in thread.posts):
        raise Api2chError("Mismatched post")
    return thread


def media_url(file: api2ch.File, base_url: str) -> str | None:
    """Only embed server-generated media paths in Telegram links and previews."""
    if not re.fullmatch(r"/?[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*", file.path):
        return None
    if any(segment in {".", ".."} for segment in file.path.split("/")):
        return None
    return file.url(base_url)
