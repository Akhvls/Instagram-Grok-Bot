from pathlib import Path

from .memory import read_json


COMMANDS_FILE = Path(__file__).resolve().parents[3] / "commands.json"


class CommandConfigError(ValueError):
    pass


def command_reply(text, owner, *former_usernames):
    words = text.casefold().split()
    addresses = {f"@{name.casefold()}" for name in (owner, *former_usernames)}
    if words and words[0] in addresses:
        words = words[1:]
    if not words or not words[0].startswith("/"):
        return None
    if words[-1] in addresses:
        words.pop()

    try:
        config = read_json(COMMANDS_FILE, {})
    except (OSError, ValueError) as error:
        raise CommandConfigError("Could not read commands.json") from error
    if not isinstance(config, dict) or not isinstance(config.get("commands"), dict):
        raise CommandConfigError("commands.json needs a commands object")
    fallback = config.get("fallback")
    reply = config["commands"].get(words[0], fallback) if len(words) == 1 else fallback
    if not isinstance(reply, str) or not reply.strip():
        raise CommandConfigError("Set a reply for this command or fallback in commands.json")
    return reply
