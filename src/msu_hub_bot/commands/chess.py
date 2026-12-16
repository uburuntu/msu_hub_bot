"""Chat chess puzzles with hidden votes and a daily, chat-local leaderboard."""

import asyncio
from collections.abc import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message

from msu_hub_bot.games.quiz import QuizService
from msu_hub_bot.providers.chess import Difficulty
from msu_hub_bot.telegram.context import bot_for
from msu_hub_bot.telegram.filters import MetaInfo


class ChessCallback(CallbackData, prefix="chess"):
    round: str
    choice: str


def parse_difficulty(arguments: Sequence[str]) -> Difficulty | None:
    """Accept no argument (normal) or exactly one known level, ignoring case."""
    match arguments:
        case []:
            return Difficulty.NORMAL
        case [level] if level.lower() in Difficulty:
            return Difficulty(level.lower())
    return None


class Chess:
    callback_data = ChessCallback

    @staticmethod
    async def process(message: Message, meta: MetaInfo, quiz: QuizService) -> Message | None:
        difficulty = parse_difficulty(meta.arguments)
        if difficulty is None:
            levels = ", ".join(Difficulty)
            async with asyncio.timeout(15):
                return await bot_for(message)(
                    message.reply(f"Не знаю такой сложности. Выбери одну: {levels}. Например: /chess harder"), request_timeout=15
                )
        return await quiz.start("chess", message, difficulty=difficulty)

    @staticmethod
    async def process_cb(query: CallbackQuery, callback_data: ChessCallback, quiz: QuizService) -> bool | None:
        if not isinstance(query.message, Message):
            async with asyncio.timeout(15):
                return await bot_for(query)(query.answer("Этот раунд недоступен."), request_timeout=15)
        return await quiz.callback("chess", query, callback_data.round, callback_data.choice)

    @staticmethod
    async def top(message: Message, quiz: QuizService) -> Message:
        try:
            async with asyncio.timeout(5):
                body = await quiz.ranking("chess", message.chat.id)
            text, entities = body.render()
            method = message.reply(text, entities=entities, parse_mode=None)
        except Exception:
            method = message.reply("Рейтинг сейчас недоступен.")
        async with asyncio.timeout(15):
            return await bot_for(message)(method, request_timeout=15)
