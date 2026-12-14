import logging
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import main


class StartupTests(unittest.TestCase):
    def test_startup_opens_log_on_first_and_next_launch(self):
        log = logging.getLogger(self.id())
        self.addCleanup(log.setLevel, log.level)
        with (
            patch.object(log, "propagate", False),
            TemporaryDirectory() as directory,
            chdir(directory),
            patch.object(main, "chdir"),
            patch.object(main, "load_dotenv", return_value=True),
            patch.object(main.logging, "getLogger", return_value=log),
            patch.object(main.asyncio, "new_event_loop", side_effect=StopIteration),
        ):
            for _ in range(2):
                with self.assertRaises(StopIteration):
                    main.main()
                handler = log.handlers.pop()
                handler.close()
            self.assertTrue(Path("logs/latest.log").is_file())
