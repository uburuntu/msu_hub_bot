"""Players can discover puzzle difficulty without leaving Telegram."""

from msu_hub_bot.texts import cmd_help


def test_help_explains_chess_puzzle_difficulty():
    lines = cmd_help.splitlines()
    assert "• Викторины: /geoguess, /chess, /art, /pokemon" in lines
    (usage,) = [line for line in lines if line.startswith("• /chess harder")]
    assert "easiest, easier, normal (по умолчанию), harder, hardest" in usage
