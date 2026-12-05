"""Small shared helpers for Babu's tests."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


class TempFolder(unittest.TestCase):
    """Gives each test an empty folder that is deleted afterwards."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
