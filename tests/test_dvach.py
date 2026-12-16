"""Exercise the installed api2ch client through the bot's real aiogram routes."""

import os
from xml.etree import ElementTree

import httpx
import pytest
from aiogram import Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Update

from msu_hub_bot.commands.dvach import Dvach, DvachCallback, for_publish
from msu_hub_bot.providers import dvach
from msu_hub_bot.settings import settings
from msu_hub_bot.telegram.state import (
    ReleasableEventIsolation,
    SelectiveIsolationMiddleware,
    StateContextMiddleware,
    TopicFSMContextMiddleware,
)
from msu_hub_bot.telegram.wrapper import BotWrapper
from telegram_helpers import RecordingSession, make_message
from test_dispatch_contract import router


@pytest.fixture
async def dispatch():
    session = RecordingSession()
    bot = BotWrapper("123456789:" + "a" * 35, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dispatcher = Dispatcher(disable_fsm=True)
    dispatcher.update.outer_middleware(StateContextMiddleware())
    fsm = TopicFSMContextMiddleware(MemoryStorage(), ReleasableEventIsolation())
    dispatcher.update.outer_middleware(fsm)
    for observer in (dispatcher.message, dispatcher.callback_query):
        observer.middleware(SelectiveIsolationMiddleware())
    dispatcher.include_router(router())

    async def feed(client, text="", *, button=None, group=False):
        session.methods.clear()
        chat = {"id": -100, "type": "supergroup"} if group else {"id": 42, "type": "private"}
        message = make_message(bot, text=text, chat=chat, message_id=55, message_thread_id=33 if group else None, is_topic_message=group)
        if button is None:
            update = Update(update_id=1, message=message)
        else:
            query = CallbackQuery(id="test", chat_instance="test", from_user=message.from_user, data=button, message=message)
            update = Update(update_id=2, callback_query=query)
        await dispatcher.feed_update(bot, update, dvach=client)
        return [m for m in session.methods if m.__api_method__ != "getMe"]

    try:
        yield feed
    finally:
        await fsm.close()
        await session.close()


def summary(num, views):
    return dict(num=num, subject=f"Thread {num}", comment="", views=views, timestamp=1, lasthit=2, posts_count=3, score=1.0)


def post(num=7, **fields):
    return {
        "board": "pr",
        "num": num,
        "parent": 0 if num == 7 else 7,
        "timestamp": 1,
        "date": "",
        "lasthit": 2,
        "views": 5,
        "sticky": 0,
        "closed": 0,
        "op": 0,
        "endless": 0,
        "banned": 0,
        "files": None,
        "subject": "A &amp; B",
        "comment": "First<br>line",
        **fields,
    }


def board():
    board = dict.fromkeys(
        (
            "enable_dices enable_flags enable_icons enable_likes enable_names enable_oekaki enable_posting "
            "enable_sage enable_shield enable_thread_tags enable_trips"
        ).split(),
        False,
    )
    board.update(
        id="pr",
        name="Programming",
        category="Test",
        default_name="",
        enable_subject=True,
        threads_per_page=20,
        max_pages=10,
        max_comment=1000,
        max_files_size=1024,
        bump_limit=500,
    )
    return board


def mobile(item):
    return {"result": 1, "post": item}


def attachment(kind, ext, size=1):
    name = f"image.{ext}"
    return dict(
        type=kind,
        name=name,
        fullname="Example & file",
        size=size,
        path=f"/pr/src/7/{name}",
        thumbnail="/pr/thumb/7/preview.jpg",
        height=8,
        width=8,
        tn_height=4,
        tn_width=4,
    )


@pytest.fixture
def responses():
    return {
        "/pr/threads.json": {"board": "pr", "threads": [summary(1, 2), summary(7, 8), summary(3, 8)]},
        "/api/mobile/v2/boards": [board()],
        "/api/mobile/v2/post/pr/7": mobile(post(files=[attachment(9, "webp")])),
        "/api/mobile/v2/post/pr/9": mobile(post(9, comment="Reply &lt;tag&gt; &amp; <span>text</span>")),
    }


@pytest.fixture
def paths():
    return []


@pytest.fixture
async def client(responses, paths):
    def respond(request):
        assert request.method == "GET" and request.url.host == "2ch.hk"
        paths.append(request.url.path)
        data = responses.get(request.url.path)
        if isinstance(data, Exception):
            raise data
        if isinstance(data, httpx.Response):
            return data
        if data is None:
            return httpx.Response(404, text="Missing")
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        async with dvach.Api2chAsync(client=http, base_url=dvach.API_BASE) as client:
            yield client
        assert not http.is_closed


@pytest.mark.parametrize("command", ["/2ch pr", "/dvach pr"])
async def test_top_refresh_and_open_through_dispatch(client, dispatch, command):
    (listing,) = await dispatch(client, command)
    assert listing.__api_method__ == "sendMessage"
    assert listing.text.index("Thread 7") < listing.text.index("Thread 3") < listing.text.index("Thread 1")
    refresh, buttons = listing.reply_markup.inline_keyboard
    assert refresh[0].callback_data == "thread_pr_update"
    assert buttons[0].callback_data == "thread_pr_https://2ch.hk/pr/res/7.html"
    answer, edit = await dispatch(client, button=refresh[0].callback_data)
    assert answer.__api_method__ == "answerCallbackQuery" and edit.__api_method__ == "editMessageText"
    assert edit.text == listing.text
    answer, reply = await dispatch(client, button=buttons[0].callback_data)
    assert answer.text == "✅" and reply.__api_method__ == "sendMessage"
    assert "https://2ch.hk/pr/res/7.html#7" in reply.text
    assert "https://2ch.hk/pr/src/7/image.webp" in reply.text
    assert "<b>A &amp; B</b>" in reply.text and "First\nline" in reply.text
    assert "Запрос участника" not in reply.text
    assert reply.reply_parameters.message_id == 55


@pytest.mark.parametrize("command, board", [("/2ch", "b"), ("/dvach new_board", "new_board")])
async def test_default_and_new_boards(client, dispatch, responses, command, board):
    responses[f"/{board}/threads.json"] = {"board": board, "threads": [summary(i, 100 - i) for i in range(1, 30)]}
    (listing,) = await dispatch(client, command)
    rows = listing.reply_markup.inline_keyboard
    assert [len(row) for row in rows] == [1, 7, 7, 7]
    assert all(len(button.callback_data.encode()) <= 64 for row in rows for button in row)
    answer, edit = await dispatch(client, button=rows[0][0].callback_data)
    assert answer.text == "✅" and edit.text == listing.text


async def test_old_buttons_and_anchored_link_in_allowed_topic(client, dispatch, monkeypatch):
    monkeypatch.setattr(settings, "dvach_chat_ids", [-100, 0, 0, 0, 0])
    answer, reply = await dispatch(client, button="thread_pr_https://2ch.pm/pr/res/7.html", group=True)
    assert "Запрос участника" in reply.text and reply.message_thread_id == 33
    assert "https://2ch.hk/pr/res/7.html" in reply.text and "2ch.pm" not in reply.text
    (anchored,) = await dispatch(client, "https://2ch.su/pr/res/7.html#9", group=True)
    assert "Reply &lt;tag&gt; &amp; text" in anchored.text and "First" not in anchored.text
    assert "https://2ch.hk/pr/res/7.html#9" in anchored.text
    assert anchored.message_thread_id == 33 and anchored.reply_parameters.message_id == 55


@pytest.mark.parametrize("host", ["2ch.hk", "2ch.su", "2ch.org", "2ch.pm", "2ch.re", "2ch.tf", "2ch.wf", "2ch.yt", "2-ch.so"])
def test_current_and_legacy_links(host):
    assert dvach.parse_link(f"https://{host}/pr/res/7.html#8") == dvach.ThreadLink("pr", 7, 8)


@pytest.mark.parametrize(
    "url", ["https://2ch.hk.evil.invalid/pr/res/7.html", "https://a@2ch.pm/pr/res/7.html", "https://[", "https://2ch.hk/pr/res/0.html"]
)
def test_unrelated_or_invalid_link(url):
    assert not Dvach.link_filter(make_message(text=url))


@pytest.mark.parametrize("button", ["thread_pr_update", "thread_pr_https://2ch.hk/pr/res/7.html"])
async def test_callback_in_nonpermitted_group_never_calls_client(dispatch, button):
    (answer,) = await dispatch(None, button=button, group=True)
    assert answer.__api_method__ == "answerCallbackQuery" and "недоступна" in answer.text


async def test_mismatched_board_in_callback_never_calls_client(dispatch):
    (answer,) = await dispatch(None, button="thread_pr_https://2ch.hk/hw/res/7.html")
    assert answer.__api_method__ == "answerCallbackQuery" and not answer.text


async def test_unchanged_refresh_acknowledges_exactly_once(client, dispatch, monkeypatch):
    original = RecordingSession.make_request

    async def unchanged(session, bot, method, timeout=None):
        if method.__api_method__ == "editMessageText":
            raise TelegramBadRequest(method=method, message="message is not modified")
        return await original(session, bot, method, timeout)

    monkeypatch.setattr(RecordingSession, "make_request", unchanged)
    (answer,) = await dispatch(client, button="thread_pr_update")
    assert answer.__api_method__ == "answerCallbackQuery" and answer.text == "✅"


@pytest.mark.parametrize("payload", [None, httpx.ReadTimeout("timeout"), httpx.Response(200, text="broken"), {"board": "pr"}])
async def test_board_and_refresh_errors_are_acknowledged(client, dispatch, responses, payload):
    responses["/pr/threads.json"] = payload
    (reply,) = await dispatch(client, "/2ch pr")
    assert "недоступна" in reply.text
    (answer,) = await dispatch(client, button="thread_pr_update")
    assert answer.__api_method__ == "answerCallbackQuery" and "недоступна" in answer.text


@pytest.mark.parametrize(
    "payload",
    [
        {"result": 1},
        mobile(post(9)),
        mobile(post(board="hw")),
        mobile(post(parent=1)),
        None,
        {"result": 0, "error": {"code": -31, "message": "gone"}},
    ],
)
async def test_missing_thread_is_quiet_on_auto_links(client, dispatch, responses, payload):
    responses["/api/mobile/v2/post/pr/7"] = payload
    (answer,) = await dispatch(client, button="thread_pr_https://2ch.hk/pr/res/7.html")
    assert "недоступен" in answer.text
    assert await dispatch(client, "https://2ch.hk/pr/res/7.html") == []


async def test_anchored_reply_uses_one_mobile_read_and_reuses_board_settings(client, dispatch, paths):
    await dispatch(client, "https://2ch.pm/pr/res/7.html")
    await dispatch(client, "https://2ch.org/pr/res/7.html#9")
    assert paths == ["/api/mobile/v2/post/pr/7", "/api/mobile/v2/boards", "/api/mobile/v2/post/pr/9"]


@pytest.mark.parametrize("payload", [mobile(post(9, parent=8)), {"result": 0, "error": {"code": -31, "message": "gone"}}])
async def test_deleted_or_mismatched_reply_does_not_show_the_op(client, dispatch, paths, responses, payload):
    responses["/api/mobile/v2/post/pr/9"] = payload
    assert await dispatch(client, "https://2ch.hk/pr/res/7.html#9") == []
    assert paths == ["/api/mobile/v2/post/pr/9"]


@pytest.mark.parametrize("directory", [[{**board(), "enable_subject": False}], httpx.ReadTimeout("timeout")])
async def test_hidden_subject_or_directory_outage_still_shows_post(client, dispatch, responses, directory):
    responses["/api/mobile/v2/boards"] = directory
    (reply,) = await dispatch(client, "https://2ch.hk/pr/res/7.html")
    assert "First" in reply.text and "A &amp; B" not in reply.text


async def test_no_subject_skips_directory(client, dispatch, responses, paths):
    responses["/api/mobile/v2/post/pr/7"] = mobile(post(subject=""))
    await dispatch(client, "https://2ch.hk/pr/res/7.html")
    assert paths == ["/api/mobile/v2/post/pr/7"]


def test_media_kinds_and_sizes(client):
    files = [
        attachment(1, "jpg"),
        attachment(10, "mp4"),
        attachment(6, "webm"),
        attachment(10, "mp4", 20 * 1024),
        attachment(2, "png", 5 * 1024),
    ]
    data = dvach.Post.model_validate(post(files=files))
    text, preview, photos, videos = for_publish(data, client)
    assert preview.endswith(".mp4") and not videos and len(photos) == 1 and photos[0].endswith(".jpg")
    assert "Example &amp; file" in text and "image.webm" in text and "image.png" in text
    assert "20.00 MiB" in text and "5.00 MiB" in text


@pytest.mark.parametrize("path", ['"/><b>spoof</b>', "/pr/../other", "//other.invalid/media", "https://other.invalid/file"])
def test_unsafe_media_path_never_becomes_a_preview(path, client):
    data = dvach.Post.model_validate(post(files=[{**attachment(1, "jpg"), "path": path}]))
    text, preview, photos, videos = for_publish(data, client)
    assert not (preview or photos or videos) and path not in text


async def test_long_hostile_text_is_split_after_escaping(client, dispatch, responses):
    responses["/api/mobile/v2/post/pr/7"] = mobile(post(comment="&lt;not-html&gt; &amp; " * 700))
    replies = await dispatch(client, "https://2ch.org/pr/res/7.html")
    assert len(replies) > 1
    for reply in replies:
        root = ElementTree.fromstring(f"<root>{reply.text}</root>")
        assert len("".join(root.itertext()).encode("utf-16-le")) <= 8192
        assert "<not-html>" not in reply.text
    assert sum(reply.text.count("&lt;not-html&gt;") for reply in replies) == 700


@pytest.mark.skipif(os.environ.get("HUB_TEST_DVACH_LIVE") != "1", reason="Opt in to anonymous live 2ch reads")
@pytest.mark.enable_socket
@pytest.mark.parametrize(("command", "board"), [("2ch", "pr"), ("dvach", "hw")])
async def test_live_dvach(dispatch, command, board):
    """Live SDK, real dispatcher and bot wrapper. Only the Telegram transport is synthetic."""
    async with dvach.create_client() as client:
        http = client.client
        (listing,) = await dispatch(client, f"/{command} {board}")
        rows = listing.reply_markup.inline_keyboard
        assert len(rows) > 1
        ack, edit = await dispatch(client, button=rows[0][0].callback_data)
        assert ack.text == "✅" and edit.__api_method__ == "editMessageText"
        for item in rows[1][:3]:
            button = item.callback_data
            selected = DvachCallback.unpack(button)
            link = dvach.parse_link(selected.url)
            assert link and link.board == board
            num = link.thread_id
            live_thread = await client.thread(board, num)
            if len(live_thread.posts) > 1:
                break
        else:
            pytest.fail(f"No multi-post thread found among the top threads on /{board}/")
        # Discovery above is test setup. Measure only the two user-triggered previews.
        requests = []

        async def record(request):
            requests.append(request.url.path)

        http.event_hooks["request"].append(record)
        answer, *replies = await dispatch(client, button=button)
        assert answer.text == "✅" and replies
        assert f"/{board}/res/{num}.html#{num}" in replies[0].text
        reply = live_thread.posts[len(live_thread.posts) // 2]
        assert reply.parent == num
        anchored = await dispatch(client, client.url_for(reply))
        assert f".html#{reply.num}" in anchored[0].text
        assert [p for p in requests if p != "/api/mobile/v2/boards"] == [
            f"/api/mobile/v2/post/{board}/{num}",
            f"/api/mobile/v2/post/{board}/{reply.num}",
        ]
    assert http.is_closed
