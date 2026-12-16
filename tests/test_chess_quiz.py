"""Chess command difficulty survives publication, worker restarts and final scoring."""

import pytest
from aiogram.methods import SendMessage, SendPhoto

from msu_hub_bot.commands.chess import Chess, ChessCallback, parse_difficulty
from msu_hub_bot.commands.chess_view import DIFFICULTY_LABELS
from msu_hub_bot.games import definitions
from msu_hub_bot.providers.chess import Difficulty
from msu_hub_bot.telegram.filters import MetaCommand
from quiz_helpers import click, edits, restart, rig as rig, settle, text_of

LEVELS = ("easiest", "easier", "normal", "harder", "hardest")


def level_line(level):
    return f"Сложность: {DIFFICULTY_LABELS[Difficulty(level)]}."


async def command(rig, text):
    message = rig.message.model_copy(update={"text": text})
    matched = await MetaCommand("chess")(message, rig.bot)
    assert isinstance(matched, dict)
    await Chess.process(message, matched["meta"], rig.quiz)


async def assert_restarted_captions(rig, record, level):
    await click(rig, record, 0)
    await settle(rig)
    opened = text_of(edits(rig)[-1])
    assert "Ответили: 1" in opened and level_line(level) in opened.splitlines()
    await click(rig, record, "finish")
    await settle(rig)
    closed = text_of(edits(rig)[-1])
    assert "Правильный ход" in closed and level_line(level) in closed.splitlines()


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ([], Difficulty.NORMAL),
        *[([level], Difficulty(level)) for level in LEVELS],
        (["HARDEST"], Difficulty.HARDEST),
        (["EaSiEr"], Difficulty.EASIER),
        (["expert"], None),
        ([""], None),
        (["harder", "extra"], None),
        (["easier", "normal"], None),
    ],
)
def test_difficulty_accepts_one_known_level_ignoring_case(arguments, expected):
    assert parse_difficulty(arguments) == expected


def test_every_difficulty_has_a_russian_label():
    assert set(DIFFICULTY_LABELS) == set(Difficulty)
    assert [str(level) for level in Difficulty] == list(LEVELS)


@pytest.mark.parametrize("rig", ["chess"], indirect=True)
@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("/chess", "normal"),
        ("/chess easiest", "easiest"),
        ("/chess easier", "easier"),
        ("/chess normal", "normal"),
        ("  /ChEsS@Test_Bot\t\n  HaRdEr   ", "harder"),
        ("/chess hardest", "hardest"),
        ("Решаем? #chess_HARDEST", "hardest"),
    ],
)
async def test_command_selects_provider_difficulty_and_preserves_it_across_restart(rig, text, level):
    await command(rig, text)
    definitions.random_puzzle.assert_awaited_once_with((), difficulty=level)
    (photo,) = [method for method in rig.session.methods if isinstance(method, SendPhoto)]
    assert level_line(level) in photo.caption.splitlines()
    token = ChessCallback.unpack(photo.reply_markup.inline_keyboard[0][0].callback_data).round
    restart(rig)
    record = await rig.quiz.round("chess", rig.message.chat.id, token)
    assert record.value.question.difficulty == level
    await assert_restarted_captions(rig, record, level)
    definitions.random_puzzle.assert_awaited_once()


@pytest.mark.parametrize("rig", ["chess"], indirect=True)
async def test_command_addressed_to_another_bot_is_ignored(rig):
    message = rig.message.model_copy(update={"text": "/chess@other_bot harder"})
    assert await MetaCommand("chess")(message, rig.bot) is False


@pytest.mark.parametrize("rig", ["chess"], indirect=True)
@pytest.mark.parametrize("text", ["/chess expert", "/chess harder extra", "/chess easier normal", "#chess_impossible"])
async def test_invalid_difficulty_replies_before_loading_or_reserving_slot(rig, text):
    await command(rig, text)
    definitions.random_puzzle.assert_not_awaited()
    assert not any(operation == "commit" for operation, _ in rig.backend.calls)
    (reply,) = rig.session.methods
    assert isinstance(reply, SendMessage)
    assert reply.reply_parameters.message_id == rig.message.message_id
    assert reply.text.startswith("Не знаю такой сложности.")
    assert ", ".join(LEVELS) in reply.text and "/chess harder" in reply.text


@pytest.mark.parametrize("rig", ["chess"], indirect=True)
async def test_legacy_question_without_difficulty_renders_normal_on_restart(rig):
    await command(rig, "/chess hardest")
    (row,) = [row for row in rig.backend.records.values() if row["collection"] == "rounds"]
    del row["payload"]["question"]["difficulty"]
    restart(rig)
    record = await rig.quiz.round("chess", rig.message.chat.id, row["key"])
    await assert_restarted_captions(rig, record, "normal")
    definitions.random_puzzle.assert_awaited_once()
