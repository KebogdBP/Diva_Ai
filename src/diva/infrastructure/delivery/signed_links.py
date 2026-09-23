"""Short-lived HMAC links for artifacts too large for Telegram delivery."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from diva.core.artifacts import Artifact
from diva.core.errors import ValidationError
from diva.core.time import Clock


@dataclass(frozen=True, slots=True)
class SignedLinkPolicy:
    ttl: timedelta = timedelta(minutes=15)

    def __post_init__(self) -> None:
        if self.ttl <= timedelta(0):
            raise ValidationError("temporary link TTL must be positive")


class SignedTemporaryLinkProvider:
    def __init__(
        self,
        base_url: str,
        secret: bytes,
        clock: Clock,
        policy: SignedLinkPolicy = SignedLinkPolicy(),
    ) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValidationError("temporary link base URL must be absolute HTTP(S)")
        if parsed.username is not None or parsed.password is not None:
            raise ValidationError("temporary link base URL must not contain credentials")
        if len(secret) < 32:
            raise ValidationError("temporary link secret must contain at least 32 bytes")
        self._base_url = base_url.rstrip("/")
        self._secret = secret
        self._clock = clock
        self._policy = policy

    async def create_link(self, artifact: Artifact) -> str:
        expires = int((self._clock.now() + self._policy.ttl).timestamp())
        signature = self._signature(artifact, expires)
        query = urlencode({"expires": expires, "signature": signature})
        return f"{self._base_url}/artifacts/{artifact.id}?{query}"

    def verify(self, artifact: Artifact, *, expires: int, signature: str) -> bool:
        if expires < int(self._clock.now().timestamp()):
            return False
        expected = self._signature(artifact, expires)
        return hmac.compare_digest(expected, signature)

    def _signature(self, artifact: Artifact, expires: int) -> str:
        payload = f"{artifact.id}:{artifact.owner_user_id}:{expires}".encode()
        return hmac.new(self._secret, payload, hashlib.sha256).hexdigest()
