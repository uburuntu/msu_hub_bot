from collections.abc import Iterable
from contextlib import suppress
from functools import partial
from html import escape
from urllib.parse import urlsplit

from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.utils.markdown import hbold, hcode, hide_link, hitalic, hlink

from msu_hub_bot.caching import cached_async
from msu_hub_bot.providers import dvach as api2ch
from msu_hub_bot.settings import settings
from msu_hub_bot.telegram.callbacks import CallbackCommandBase
from msu_hub_bot.telegram.links.vk import split_html
from msu_hub_bot.telegram.wrapper import BotWrapper
from msu_hub_bot.utils import megabytes, one_liner


class DvachCallback(CallbackData, prefix="thread", sep="_"):
    board: str
    url: str


class Dvach(CallbackCommandBase):
    callback_data = DvachCallback

    @staticmethod
    def restriction_filter(event: Message | CallbackQuery) -> bool:
        message = event if isinstance(event, Message) else event.message
        return message is not None and (message.chat.type == ChatType.PRIVATE or message.chat.id in settings.dvach_chat_ids)

    @classmethod
    def keyboard(cls, board: str, urls: Iterable[str]) -> InlineKeyboardMarkup:
        def pack(url: str) -> str:
            # Keep the old wire format. An underscore in a board ID conflicts with the separator.
            return DvachCallback(board=board.replace("_", "%5F"), url=url.replace("_", "%5F")).pack()

        keyboard = InlineKeyboardBuilder()
        keyboard.row(InlineKeyboardButton(text="Обновить 🔄", callback_data=pack("update")))
        numbered = InlineKeyboardBuilder()
        for i, url in enumerate(urls, start=1):
            numbered.add(InlineKeyboardButton(text=str(i), callback_data=pack(url)))
        numbered.adjust(7)
        keyboard.attach(numbered)
        return keyboard.as_markup()

    @classmethod
    @cached_async(ttl=3 * 60, noself=True)
    async def board_top(cls, board: str, dvach: api2ch.Api2chAsync, count: int = 21) -> tuple[str, InlineKeyboardMarkup]:
        threads = await api2ch.top_threads(dvach, board, count)
        text = f"📝 Топ тредов доски {hcode(board)}:\n\n"
        urls = []
        for i, thread in enumerate(threads, start=1):
            url = thread.url(board, dvach.api_base)
            title = one_liner(thread.header.strip() or thread.body_text.strip() or f"№{thread.num}", 75)
            text += f"{i:>2}. {hlink(title, url)} | {hbold(thread.posts_count)} 💬\n\n"
            urls.append(url)
        if not threads:
            text += "Пока нет тредов."
        return text, cls.keyboard(board, urls)

    @classmethod
    async def process(cls, message: Message, dvach: api2ch.Api2chAsync) -> Message:
        args = (message.text or message.caption or "").split()
        board = args[1] if len(args) > 1 else "b"
        try:
            text, reply_markup = await cls.board_top(board, dvach)
        except api2ch.Api2chError, TimeoutError, ValueError:
            return await message.reply(f"🤷🏻‍♂️ Доска {hcode(board[:64])} недоступна")
        return await message.reply(text, reply_markup=reply_markup, disable_web_page_preview=True)

    @classmethod
    async def process_cb(
        cls, query: CallbackQuery, callback_data: DvachCallback, dvach: api2ch.Api2chAsync, bot: BotWrapper
    ) -> Message | bool | None:
        m = query.message
        if not isinstance(m, Message) or not cls.restriction_filter(query):
            return await query.answer("Эта кнопка уже недоступна.")
        board, url = callback_data.board.replace("%5F", "_"), callback_data.url.replace("%5F", "_")
        if url == "update":
            try:
                text, reply_markup = await cls.board_top(board, dvach)
            except api2ch.Api2chError, TimeoutError, ValueError:
                return await query.answer("🤷🏻‍♂️ Доска недоступна")
            await query.answer(text="✅", cache_time=3 * 60)
            with suppress(TelegramBadRequest):
                return await m.edit_text(text, reply_markup=reply_markup, disable_web_page_preview=True)
            return None

        valid, target, thread_id = api2ch.parse_url(url)
        if not valid or target != board:
            return await query.answer()
        try:
            thread = await api2ch.read_thread(dvach, board, thread_id)
        except api2ch.Api2chError, TimeoutError:
            return await query.answer(text="🤷🏻‍♂️ Тред недоступен", cache_time=cls.cache_time_10m)

        await query.answer(text="✅", cache_time=cls.cache_time_10m)
        attribution = "" if m.chat.type == ChatType.PRIVATE else f"\n\n— Запрос участника {query.from_user.mention_html()}"
        return await _publish(bot, m, thread, thread.posts[0], dvach.api_base, attribution)

    @classmethod
    def link_filter(cls, message: Message) -> bool:
        return api2ch.parse_url(message.text or message.caption or "")[0]

    @classmethod
    async def process_link(cls, message: Message, dvach: api2ch.Api2chAsync, bot: BotWrapper) -> Message | bool | None:
        url = message.text or message.caption or ""
        valid, board, thread_id = api2ch.parse_url(url)
        if not valid:
            return True
        try:
            thread = await api2ch.read_thread(dvach, board, thread_id)
        except api2ch.Api2chError, TimeoutError:
            return True

        fragment = urlsplit(url).fragment
        post = next((p for p in thread.posts if str(p.num) == fragment), thread.posts[0])
        return await _publish(bot, message, thread, post, dvach.api_base)


async def _publish(
    bot: BotWrapper, message: Message, thread: api2ch.ResponseThread, post: api2ch.Post, base_url: str, attribution: str = ""
) -> Message | None:
    text, preview, photos, videos = for_publish(post, thread, base_url)
    board, number = thread.board.id, thread.current_thread
    link = hlink(f"{board}/{number}", f"{base_url}/{board}/res/{number}.html")
    return await bot.send_super_message(
        hbold("🗞 Тред ") + link + "\n" + text + attribution,
        preview,
        photos,
        videos,
        message.chat.id,
        message.message_id,
        message_thread_id=message.message_thread_id,
        text_splitter=partial(split_html, limit=4095, max_bytes=32768 - len(hide_link(preview).encode()), max_links=99),
    )


def for_publish(post: api2ch.Post, thread: api2ch.ResponseThread, base_url: str = api2ch.API_BASE) -> tuple[str, str, list[str], list[str]]:
    time = post.dt().strftime("%d/%m/%y %H:%M")
    text = f"{hitalic(time)} | Пост №{hlink(str(post.num), post.url(base_url))}:\n\n"
    if thread.board.enable_subject and post.header:
        text += f"{hbold(post.header[:200])}\n"
    # v2 body includes untrusted HTML, including decoded entities and unsupported tags.
    text += escape(post.body_text, quote=False) + "\n\n"

    photos: list[str] = []
    videos: list[str] = []
    links = []
    for file in post.files:
        url = api2ch.media_url(file, base_url)
        if url is None:
            continue
        if file.type == api2ch.FileType.mp4 and file.size_bytes < megabytes(20):
            videos.append(url)
        elif file.type in (
            api2ch.FileType.jpeg,
            api2ch.FileType.png,
            api2ch.FileType.webp,
            api2ch.FileType.gif,
            api2ch.FileType.apng,
            api2ch.FileType.bmp,
            api2ch.FileType.sticker,
        ) and file.size_bytes < megabytes(5):
            photos.append(url)
        else:
            links.append(f"{hlink(file.original_name, url)}, {file.size_string}")

    preview = ""
    if len(photos) + len(videos) == 1:
        preview = (photos or videos).pop()
    elif len(photos) == len(videos) == 1:
        preview = videos.pop()
    if links:
        text += ("— Файлы:\n" if len(links) > 1 else "— Файл:\n") + "\n".join(links)
    return text, preview, photos, videos
