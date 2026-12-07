"""Opt-in integration test against a configured Ninja sandbox KYC flow.

Run only after configuring an official sandbox secret and a flow with NIN/BVN,
selfie, liveness, and the PaySplit webhook URL. This creates a sandbox session.
"""

import os
import unittest
from uuid import uuid4

from app.services.ninja_kyc import NinjaKycClient


@unittest.skipUnless(
    os.getenv("RUN_NINJA_SANDBOX_INTEGRATION") == "1",
    "Set RUN_NINJA_SANDBOX_INTEGRATION=1 to contact Ninja's sandbox.",
)
class NinjaSandboxIntegrationTests(unittest.TestCase):
    def test_create_hosted_sandbox_kyc_session(self) -> None:
        result = NinjaKycClient().create_link(str(uuid4()))
        self.assertTrue(result.id.startswith("vs_"))
        self.assertEqual(result.status, "pending")
        self.assertTrue(result.sandbox)
        self.assertEqual(result.url.host, "www.ninja.ng")
