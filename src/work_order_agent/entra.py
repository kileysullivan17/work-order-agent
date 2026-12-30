"""Sign-in with Microsoft Entra ID: OpenID Connect, authorization code flow with PKCE.

The browser goes to Entra with a one-time state, nonce and code challenge, and comes back
with a code. The service swaps the code for an ID token and believes the token only after
checking its signature, issuer, audience, directory, expiry and nonce.

To swap a code the service must prove which app it is. It holds no client secret: on
Cloud Run it presents the identity token Google gives its service account, which the app
registration in Entra trusts (a federated credential). A client secret can be set instead
to try sign-in on your own machine.
"""

import base64
import hashlib
import logging
import secrets
from dataclasses import astuple, dataclass
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from .permissions import ROLES

log = logging.getLogger(__name__)

AUTHORITY = "https://login.microsoftonline.com"
GOOGLE_IDENTITY = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"
)
TOKEN_EXCHANGE = "api://AzureADTokenExchange"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
# Clocks may differ by this much when a token's times are checked.
LEEWAY_SECONDS = 60

FAILED, NO_ROLE = "sign-in-failed", "no-role"


class NotSignedIn(Exception):
    """Nobody is signed in. `reason` is FAILED or NO_ROLE; the details go to the log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Attempt:
    """What one browser needs to finish the sign-in it started. Kept in its own cookie."""

    state: str
    nonce: str
    verifier: str

    def to_cookie(self) -> str:
        return ".".join(astuple(self))

    @classmethod
    def from_cookie(cls, value: str | None) -> "Attempt | None":
        parts = (value or "").split(".")
        return cls(*parts) if len(parts) == 3 and all(parts) else None


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    role: str


async def credential(http: httpx.AsyncClient, secret: str | None = None) -> dict:
    """What proves to Entra which app is asking: the service's Google identity."""
    if secret:
        return {"client_secret": secret}
    identity = await http.get(
        GOOGLE_IDENTITY,
        params={"audience": TOKEN_EXCHANGE},
        headers={"Metadata-Flavor": "Google"},
    )
    identity.raise_for_status()
    return {"client_assertion_type": ASSERTION_TYPE, "client_assertion": identity.text}


class Entra:
    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        redirect_uri: str,
        client_secret: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.tenant_id, self.client_id = tenant_id, client_id
        self.redirect_uri = redirect_uri
        self._secret, self._transport = client_secret, transport

    @property
    def origin(self) -> str:
        """The one address Entra sends people back to, so sign-in has to start there."""
        parts = urlsplit(self.redirect_uri)
        return f"{parts.scheme}://{parts.netloc}"

    def start(self) -> Attempt:
        return Attempt(*(secrets.token_urlsafe(32) for _ in range(3)))

    def sign_in_url(self, attempt: Attempt) -> str:
        digest = hashlib.sha256(attempt.verifier.encode()).digest()
        query = {
            "client_id": self.client_id,
            "response_type": "code",
            "response_mode": "query",
            "redirect_uri": self.redirect_uri,
            "scope": "openid profile",
            "state": attempt.state,
            "nonce": attempt.nonce,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{AUTHORITY}/{self.tenant_id}/oauth2/v2.0/authorize?{urlencode(query)}"

    async def redeem(self, code: str, attempt: Attempt) -> Person:
        """The person a one-time code stands for, or NotSignedIn."""
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=10) as http:
                token = await self._id_token(http, code, attempt)
                keys = await http.get(f"{AUTHORITY}/{self.tenant_id}/discovery/v2.0/keys")
                keys.raise_for_status()
            claims = self._check(token, keys.json(), attempt)
        except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as e:
            # The message names the check that failed, never the token.
            log.warning("Sign-in failed: %s: %s", type(e).__name__, e)
            raise NotSignedIn(FAILED) from e
        roles = claims.get("roles")
        if not isinstance(roles, list) or len(roles) != 1 or roles[0] not in ROLES:
            raise NotSignedIn(NO_ROLE)
        return Person(id=claims["oid"], name=str(claims.get("name") or "Unnamed"), role=roles[0])

    async def _id_token(self, http: httpx.AsyncClient, code: str, attempt: Attempt) -> str:
        form = {
            "client_id": self.client_id,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "code_verifier": attempt.verifier,
            **await credential(http, self._secret),
        }
        answer = await http.post(f"{AUTHORITY}/{self.tenant_id}/oauth2/v2.0/token", data=form)
        if answer.status_code != 200:
            said = answer.json()
            raise ValueError(f"Entra answered {said.get('error')} {said.get('error_codes', '')}")
        return answer.json()["id_token"]

    def _check(self, token: str, keys: dict, attempt: Attempt) -> dict:
        key = jwt.PyJWKSet.from_dict(keys)[jwt.get_unverified_header(token)["kid"]]
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=self.client_id,
            issuer=f"{AUTHORITY}/{self.tenant_id}/v2.0",
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "aud", "iss", "tid", "oid", "nonce"]},
        )
        if claims["tid"] != self.tenant_id:
            raise ValueError("The token is from another directory")
        if not secrets.compare_digest(str(claims["nonce"]).encode(), attempt.nonce.encode()):
            raise ValueError("The nonce is not this attempt's")
        return claims


def make_entra(settings) -> Entra | None:
    """Sign-in, if the service is set up for it. Without it, everyone is a guest."""
    needed = (settings.entra_tenant_id, settings.entra_client_id, settings.entra_redirect_uri)
    if not all(needed):
        return None
    return Entra(*needed, client_secret=settings.entra_client_secret)
