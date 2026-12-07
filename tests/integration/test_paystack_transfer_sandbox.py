"""Opt-in Paystack Test Mode transfer verification against the official sandbox."""

import os
import unittest
from uuid import uuid4

from app.services.paystack import PaystackClient


@unittest.skipUnless(
    os.getenv("RUN_PAYSTACK_TRANSFER_SANDBOX_INTEGRATION") == "1"
    and os.getenv("PAYSTACK_SECRET_KEY", "").startswith("sk_test_"),
    "Set RUN_PAYSTACK_TRANSFER_SANDBOX_INTEGRATION=1 and PAYSTACK_SECRET_KEY=sk_test_... to call Paystack Test Mode.",
)
class PaystackTransferSandboxTests(unittest.IsolatedAsyncioTestCase):
    async def test_test_recipient_transfer_is_confirmed_by_provider(self):
        client = PaystackClient()
        recipient = await client.create_test_transfer_recipient(
            name="PaySplit Test Recipient", account_number="1000000001", bank_code="057",
        )
        reference = f"psd_{uuid4().hex}"
        initiated = await client.initiate_test_transfer(
            amount_kobo=100_000, recipient_code=recipient["recipient_code"],
            reference=reference, reason="Opt-in PaySplit sandbox verification",
        )
        self.assertEqual(initiated["domain"], "test")
        verified = await client.verify_test_transfer(reference)
        self.assertEqual(verified["domain"], "test")
        self.assertEqual(verified["reference"], reference)
        self.assertEqual(verified["currency"], "NGN")
        self.assertEqual(verified["amount"], 100_000)
        self.assertIn(verified["status"], {"success", "pending", "otp", "failed", "reversed"})


if __name__ == "__main__":
    unittest.main()
