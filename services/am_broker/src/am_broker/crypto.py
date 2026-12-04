"""Vault crypto and secret verification (05 §5, §5.1).

AES-256-GCM with versioned master keys (`AM_BROKER_MASTER_KEYS="1:<b64>,2:<b64>"`); new
secrets use `AM_BROKER_ACTIVE_KEY_VERSION`. AAD = `"<tenant_id>:<connector>"`, so a ciphertext
cannot be moved to another tenant or connector. Wire format: base64(nonce(12) || ct || tag(16)).

Decrypted secrets live only in local variables of one request: they are never logged, cached
or put into exception messages.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
from typing import Any

import httpx
import structlog
from am_common.errors import ApiError
from am_contracts.broker_internal import SecretsRequest, SecretsResponse
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = structlog.get_logger()

NONCE_BYTES = 12
LIVE_KEY = re.compile(r"^(sk|rk)_live_")
TEST_KEY = re.compile(r"^(sk|rk)_test_[A-Za-z0-9]{10,}$")


class VaultError(Exception):
    """Decryption failed (wrong key version, tampered data or wrong tenant/connector)."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def parse_master_keys(spec: str) -> dict[int, bytes]:
    keys: dict[int, bytes] = {}
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        version, sep, b64 = part.partition(":")
        try:
            if not sep:
                raise ValueError("expected version:base64")
            key = base64.b64decode(b64, validate=True)
            ver = int(version)
        except (ValueError, binascii.Error) as exc:
            raise ValueError(f"AM_BROKER_MASTER_KEYS: bad entry for version {version!r}") from exc
        if len(key) != 32:
            raise ValueError(f"AM_BROKER_MASTER_KEYS: key {ver} must be 32 bytes")
        keys[ver] = key
    return keys


def _aad(tenant_id: str, connector: str) -> bytes:
    return f"{tenant_id}:{connector}".encode()


class Vault:
    def __init__(
        self,
        master_keys: str,
        active_version: int,
        *,
        stripe_api_base: str = "https://api.stripe.com",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.keys = parse_master_keys(master_keys)
        if active_version not in self.keys:
            raise ValueError(f"AM_BROKER_ACTIVE_KEY_VERSION={active_version} has no master key")
        self.active_version = active_version
        self.stripe_api_base = stripe_api_base.rstrip("/")
        self._transport = transport

    # --- crypto -----------------------------------------------------------------------

    def encrypt(self, tenant_id: str, connector: str, plaintext: dict[str, Any]) -> tuple[str, int]:
        nonce = os.urandom(NONCE_BYTES)
        ct = AESGCM(self.keys[self.active_version]).encrypt(
            nonce, canonical_json(plaintext).encode(), _aad(tenant_id, connector)
        )
        return base64.b64encode(nonce + ct).decode(), self.active_version

    def decrypt(
        self, tenant_id: str, connector: str, ciphertext_b64: str, key_version: int
    ) -> dict[str, Any]:
        key = self.keys.get(int(key_version))
        if key is None:
            raise VaultError(f"no master key for version {key_version}")
        try:
            raw = base64.b64decode(ciphertext_b64, validate=True)
            plain = AESGCM(key).decrypt(
                raw[:NONCE_BYTES], raw[NONCE_BYTES:], _aad(tenant_id, connector)
            )
        except (InvalidTag, binascii.Error, ValueError) as exc:
            raise VaultError("the secret could not be decrypted") from exc
        data: dict[str, Any] = json.loads(plain)
        return data

    def decrypt_ref(self, ref: dict[str, Any]) -> dict[str, Any]:
        """A `SecretRef` from control-api's back-end answer (04 §3.3)."""
        return self.decrypt(
            str(ref["tenant_id"]),
            str(ref["connector"]),
            str(ref["ciphertext_b64"]),
            int(ref["key_version"]),
        )

    # --- POST /internal/v1/secrets ----------------------------------------------------

    async def encrypt_and_verify(self, body: SecretsRequest) -> SecretsResponse:
        if body.connector != "stripe" or body.auth_kind != "api_key":
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Only stripe api_key credentials are supported",
                {"errors": [{"path": "/connector", "message": "unsupported"}]},
            )
        api_key = body.plaintext.get("api_key")
        if not isinstance(api_key, str):
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "plaintext.api_key is required",
                {"errors": [{"path": "/plaintext/api_key", "message": "required"}]},
            )
        if LIVE_KEY.match(api_key):
            raise ApiError(422, "LIVE_KEY_NOT_ALLOWED", "Only Stripe test-mode keys are allowed")
        if not TEST_KEY.match(api_key):
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "This is not a Stripe test-mode key",
                {
                    "errors": [
                        {"path": "/plaintext/api_key", "message": "expected sk_test_… or rk_test_…"}
                    ]
                },
            )
        if body.verify:
            status = await self._stripe_probe(api_key)
            if status == 401:
                log.info("secret.verify_failed", connector=body.connector, reason="401")
                return SecretsResponse(
                    ciphertext_b64="",
                    key_version=self.active_version,
                    verified=False,
                    error_code="CREDENTIAL_INVALID",
                )
        ciphertext, version = self.encrypt(str(body.tenant_id), body.connector, body.plaintext)
        return SecretsResponse(ciphertext_b64=ciphertext, key_version=version, verified=True)

    async def _stripe_probe(self, api_key: str) -> int:
        """`GET /v1/customers?limit=1`: 200 or 403 (restricted key) = authentic, 401 = not."""
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=15) as client:
                r = await client.get(
                    f"{self.stripe_api_base}/v1/customers",
                    params={"limit": 1},
                    headers={"Authorization": f"Bearer {api_key}"},
                )
        except httpx.HTTPError as exc:
            raise ApiError(
                502, "UPSTREAM_ERROR", "Could not reach Stripe", {"service": "stripe"}
            ) from exc
        if r.status_code in (200, 401, 403):
            return r.status_code
        raise ApiError(
            502, "UPSTREAM_ERROR", f"Stripe answered HTTP {r.status_code}", {"service": "stripe"}
        )
