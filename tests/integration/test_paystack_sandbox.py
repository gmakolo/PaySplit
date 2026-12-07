"""Opt-in smoke test against Paystack Test Mode; no real money is involved."""

import os
import unittest
from uuid import uuid4

from app.services.paystack import PaystackClient


ENABLED = (
    os.getenv("RUN_PAYSTACK_SANDBOX_INTEGRATION") == "1"
    and os.getenv("PAYSTACK_SECRET_KEY", "").startswith("sk_test_")
)


@unittest.skipUnless(ENABLED, "Set RUN_PAYSTACK_SANDBOX_INTEGRATION=1 and PAYSTACK_SECRET_KEY=sk_test_... to contact Paystack.")
class PaystackSandboxIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_initialize_and_verify_test_mode_transaction(self) -> None:
        client = PaystackClient()
        reference = f"ps_it_{uuid4().hex}"
        initialized = await client.initialize(
            email=f"paysplit-{uuid4().hex[:12]}@example.com", amount_kobo=10000, reference=reference
        )
        self.assertEqual(initialized["reference"], reference)
        verified = await client.verify(reference)
        self.assertEqual(verified["domain"], "test")
        self.assertEqual(verified["reference"], reference)
