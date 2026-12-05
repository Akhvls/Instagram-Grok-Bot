"""Checks slash commands (instagram/modes/tools/commands.py) against a temporary commands.json."""
import json
from unittest import mock

from instagram.modes.tools import commands
from instagram.modes.tools.commands import CommandConfigError, command_reply
from tests.helpers import TempFolder


class Commands(TempFolder):
    def use(self, config):
        path = self.tmp / "commands.json"
        path.write_text(json.dumps(config) if not isinstance(config, str) else config)
        patcher = mock.patch.object(commands, "COMMANDS_FILE", path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def setUp(self):
        super().setUp()
        self.use({"commands": {"/info": "About Babu"}, "fallback": "Unknown command"})

    def test_known_command(self):
        for text in ("/info", "@ChapriB0t /info", "/info @chaprib0t", "  /INFO  "):
            with self.subTest(text=text):
                self.assertEqual(command_reply(text, "chaprib0t"), "About Babu")

    def test_former_username_tag(self):
        self.assertEqual(command_reply("@oldname /info", "chaprib0t", "oldname"), "About Babu")

    def test_unknown_or_extra_words(self):
        self.assertEqual(command_reply("/nope", "chaprib0t"), "Unknown command")
        self.assertEqual(command_reply("/info please", "chaprib0t"), "Unknown command")

    def test_not_a_command(self):
        for text in ("hello", "@chaprib0t hey", "", "@someone /info", "what is a/b"):
            with self.subTest(text=text):
                self.assertIsNone(command_reply(text, "chaprib0t"))

    def test_broken_config(self):
        for config in ("{not json", {"commands": []}, {"commands": {}}, {"commands": {"/info": " "}}):
            with self.subTest(config=config):
                self.use(config)
                with self.assertRaises(CommandConfigError):
                    command_reply("/info", "chaprib0t")

    def test_real_commands_file_is_valid(self):
        mock.patch.stopall()
        self.assertTrue(command_reply("/info", "chaprib0t"))
        self.assertTrue(command_reply("/does-not-exist", "chaprib0t"))
