"""Local tests for the protected cron-trigger credential check."""

import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.routes.internal import validate_scheduler_token


class SchedulerTriggerAuthTests(unittest.TestCase):
    def test_rejects_when_token_is_not_configured(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPException) as raised:
                validate_scheduler_token("x" * 40)
        self.assertEqual(raised.exception.status_code, 503)

    def test_rejects_missing_or_wrong_token(self):
        with patch.dict(os.environ, {"SCHEDULER_TRIGGER_TOKEN": "a" * 40}, clear=True):
            for supplied in (None, "b" * 40):
                with self.subTest(supplied=supplied is not None):
                    with self.assertRaises(HTTPException) as raised:
                        validate_scheduler_token(supplied)
                    self.assertEqual(raised.exception.status_code, 401)

    def test_rejects_short_configured_token(self):
        with patch.dict(os.environ, {"SCHEDULER_TRIGGER_TOKEN": "short"}, clear=True):
            with self.assertRaises(HTTPException) as raised:
                validate_scheduler_token("short")
        self.assertEqual(raised.exception.status_code, 503)

    def test_accepts_matching_token(self):
        token = "a" * 40
        with patch.dict(os.environ, {"SCHEDULER_TRIGGER_TOKEN": token}, clear=True):
            self.assertIsNone(validate_scheduler_token(token))


if __name__ == "__main__":
    unittest.main()
