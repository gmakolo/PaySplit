"""Small, validated asynchronous client for Paystack's Test Mode API."""

import logging
from typing import Any
from urllib.parse import quote

import httpx

from app.config import get_paystack_settings


logger = logging.getLogger("paysplit.paystack")


class PaystackError(Exception):
    def __init__(self, message: str, *, retryable: bool = False, not_found: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.not_found = not_found


class PaystackClient:
    def __init__(self, *, timeout: float = 8.0, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url, self.secret_key, _ = get_paystack_settings()
        self.timeout = timeout
        self.transport = transport

    async def _request(self, method: str, path: str, *, json: dict | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.request(
                    method,
                    f"{self.base_url}{path}",
                    json=json,
                    headers={"Authorization": f"Bearer {self.secret_key}", "Content-Type": "application/json"},
                )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise PaystackError("Paystack is temporarily unreachable.", retryable=True) from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise PaystackError("Paystack returned an invalid response.", retryable=response.status_code >= 500) from exc
        if response.status_code == 404:
            raise PaystackError("Paystack transaction was not found.", not_found=True)
        if response.status_code >= 500 or response.status_code in {408, 429}:
            raise PaystackError("Paystack is temporarily unavailable.", retryable=True)
        if response.status_code >= 400 or not isinstance(body, dict) or body.get("status") is not True:
            # Do not propagate provider response bodies, which may contain private details.
            # Log only Paystack's short status message so operators can see why.
            message = body.get("message") if isinstance(body, dict) else None
            logger.warning(
                "Paystack rejected %s %s: HTTP %s %s",
                method, path.split("/")[1] if "/" in path else path, response.status_code,
                str(message)[:160] if message else "(no message)",
            )
            raise PaystackError("Paystack rejected the request.")
        data = body.get("data")
        if not isinstance(data, dict):
            raise PaystackError("Paystack returned an invalid response.")
        return data

    async def initialize(self, *, email: str, amount_kobo: int, reference: str) -> dict[str, Any]:
        data = await self._request(
            "POST", "/transaction/initialize",
            json={"email": email, "amount": str(amount_kobo), "currency": "NGN", "reference": reference},
        )
        if not all(isinstance(data.get(key), str) and data[key] for key in ("authorization_url", "access_code", "reference")):
            raise PaystackError("Paystack returned an invalid initialization response.")
        if data["reference"] != reference:
            raise PaystackError("Paystack returned a mismatched payment reference.")
        if not data["authorization_url"].startswith("https://checkout.paystack.com/"):
            raise PaystackError("Paystack returned an invalid checkout URL.")
        return data

    async def verify(self, reference: str) -> dict[str, Any]:
        data = await self._request("GET", f"/transaction/verify/{quote(reference, safe='')}")
        required = ("status", "reference", "amount", "currency", "domain")
        if any(key not in data for key in required):
            raise PaystackError("Paystack returned an incomplete verification response.")
        if not isinstance(data.get("amount"), int) or isinstance(data.get("amount"), bool):
            raise PaystackError("Paystack returned an invalid transaction amount.")
        return data

    async def create_customer(self, *, email: str) -> dict[str, Any]:
        data = await self._request("POST", "/customer", json={"email": email})
        if not isinstance(data.get("customer_code"), str) or not data["customer_code"].startswith("CUS_"):
            raise PaystackError("Paystack returned an invalid customer response.")
        return data

    async def fetch_customer(self, *, email: str) -> dict[str, Any]:
        """Fetch an existing customer so DVA retries can recover prior provisioning."""
        from urllib.parse import quote

        data = await self._request("GET", f"/customer/{quote(email, safe='')}")
        if not isinstance(data.get("customer_code"), str) or not data["customer_code"].startswith("CUS_"):
            raise PaystackError("Paystack returned an invalid customer response.")
        return data

    async def create_dedicated_account(self, *, customer_code: str) -> dict[str, Any]:
        data = await self._request(
            "POST", "/dedicated_account",
            json={"customer": customer_code, "preferred_bank": "test-bank"},
        )
        return self.validate_dedicated_account(data)

    async def create_test_transfer_recipient(self, *, name: str, account_number: str, bank_code: str) -> dict[str, Any]:
        # Paystack documents this Nigerian Test Mode recipient fixture. Do not
        # send customer bank details to a sandbox payout endpoint.
        if account_number != "1000000001" or bank_code != "057":
            raise PaystackError("Only Paystack's documented Nigerian test recipient is supported.")
        data = await self._request(
            "POST", "/transferrecipient",
            json={
                "type": "nuban", "name": name, "account_number": account_number,
                "bank_code": bank_code, "currency": "NGN",
            },
        )
        if (
            data.get("domain") != "test"
            or data.get("active") is not True
            or data.get("currency") != "NGN"
            or not isinstance(data.get("recipient_code"), str)
            or not data["recipient_code"].startswith("RCP_")
        ):
            raise PaystackError("Paystack did not return a valid Test Mode transfer recipient.")
        return data

    async def initiate_test_transfer(
        self, *, amount_kobo: int, recipient_code: str, reference: str, reason: str
    ) -> dict[str, Any]:
        if not reference.startswith("psd_") or len(reference) > 50:
            raise PaystackError("Invalid PaySplit test transfer reference.")
        data = await self._request(
            "POST", "/transfer",
            json={
                "source": "balance", "amount": amount_kobo, "currency": "NGN",
                "recipient": recipient_code, "reference": reference, "reason": reason[:100],
            },
        )
        if (
            data.get("domain") != "test"
            or data.get("reference") != reference
            or type(data.get("amount")) is not int
            or data.get("amount") != amount_kobo
            or data.get("currency") != "NGN"
            or data.get("recipient") is None
            or data.get("status") not in {"otp", "pending", "success", "failed", "reversed"}
        ):
            raise PaystackError("Paystack returned a mismatched Test Mode transfer response.")
        return data

    async def verify_test_transfer(self, reference: str) -> dict[str, Any]:
        from urllib.parse import quote

        data = await self._request("GET", f"/transfer/verify/{quote(reference, safe='')}")
        if (
            data.get("domain") != "test"
            or data.get("reference") != reference
            or data.get("currency") != "NGN"
            or type(data.get("amount")) is not int
            or data.get("status") not in {"otp", "pending", "success", "failed", "reversed"}
        ):
            raise PaystackError("Paystack returned an invalid Test Mode transfer verification response.")
        return data

    @staticmethod
    def validate_dedicated_account(data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise PaystackError("Paystack returned an invalid Test Mode collection account.")
        bank = data.get("bank")
        if (
            not isinstance(bank, dict)
            or bank.get("slug") != "test-bank"
            or type(data.get("id")) is not int
            or not isinstance(data.get("account_number"), str)
            or len(data["account_number"]) != 10
            or not data["account_number"].isdigit()
            or not isinstance(data.get("account_name"), str)
            or data.get("currency") != "NGN"
            or data.get("active") is not True
            or data.get("assigned") is not True
        ):
            raise PaystackError("Paystack did not return a valid Test Mode collection account.")
        return data
