"""Ninja sandbox hosted-KYC link client with strict response validation."""

from datetime import datetime
from typing import Literal

import httpx
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, ValidationError, field_validator

from app.config import get_ninja_settings


class NinjaProviderError(Exception):
    """Sanitized provider failure; does not retain or print provider response data."""

    def __init__(self, code: str, *, timeout: bool = False):
        super().__init__(code)
        self.code = code
        self.timeout = timeout


class NinjaLinkResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    url: AnyHttpUrl
    expires_at: datetime | None = None
    status: Literal["pending"]
    sandbox: Literal[True]

    @field_validator("id")
    @classmethod
    def valid_reference(cls, value: str) -> str:
        if not value.startswith("vs_") or not value[3:].isalnum():
            raise ValueError("Invalid verification reference")
        return value

    @field_validator("url")
    @classmethod
    def hosted_link_must_be_ninja_https(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.scheme != "https" or value.host != "www.ninja.ng":
            raise ValueError("Unexpected verification link host")
        return value


class NinjaKycClient:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self.transport = transport

    def create_link(self, customer_reference: str) -> NinjaLinkResponse:
        base_url, secret_key, flow_id, _ = self._settings()
        try:
            with httpx.Client(
                timeout=httpx.Timeout(10.0, connect=5.0),
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                response = client.post(
                    f"{base_url}/api/flows/{flow_id}/links",
                    headers={"Authorization": f"Bearer {secret_key}"},
                    json={"customer_ref": customer_reference},
                )
        except httpx.TimeoutException as exc:
            raise NinjaProviderError("provider_timeout", timeout=True) from exc
        except httpx.RequestError as exc:
            raise NinjaProviderError("provider_connection_error") from exc

        if response.status_code >= 500:
            raise NinjaProviderError("provider_unavailable")
        if response.status_code >= 400:
            raise NinjaProviderError("provider_request_rejected")
        try:
            return NinjaLinkResponse.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise NinjaProviderError("invalid_provider_response") from exc

    @staticmethod
    def _settings() -> tuple[str, str, str, str]:
        try:
            return get_ninja_settings()
        except RuntimeError as exc:
            raise NinjaProviderError("provider_not_configured") from exc
