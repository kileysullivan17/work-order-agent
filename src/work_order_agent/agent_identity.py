"""Who the agent is to the maintenance API: an application of its own, not a planner.

The agent sends a short-lived access token with every call. The token carries only what
the agent was granted: to read findings, and to propose drafts. Nothing it can be granted
decides a draft.

In the deployed service the token comes from Microsoft Entra ID through the OAuth 2.0
client credentials flow. As in sign-in, there is no client secret: the agent's app
registration trusts the identity Google Cloud gives the service. Where Entra is not set
up (your own machine, the tests), the service issues the same kind of token itself, with
a key that never leaves the process, so the API's checks are the same everywhere.
"""

import logging
import time
from datetime import UTC, datetime, timedelta

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from .entra import AUTHORITY, LEEWAY_SECONDS, credential

log = logging.getLogger(__name__)

READ_FINDINGS, PROPOSE_DRAFTS = "Findings.Read", "Drafts.Propose"
# A token is replaced this long before it expires, which is longer than a run can last.
RENEW_BEFORE = 600
# An unknown key makes the service ask Entra for its keys again, but not more often.
KEYS_AGAIN_AFTER = 60


class NoAgentToken(Exception):
    """The agent could not get a token, so it cannot run."""


class NotTheAgent(Exception):
    """A token that is not the agent's, or no longer good."""


def check(token: str, key, *, audience: str, issuer: str, tenant: str, agent: str) -> frozenset:
    """What the token grants, once everything it says about itself holds."""
    claims = jwt.decode(
        token,
        key,
        algorithms=["RS256"],
        audience=audience,
        issuer=issuer,
        leeway=LEEWAY_SECONDS,
        options={"require": ["exp", "iat", "aud", "iss", "tid", "azp"]},
    )
    if claims["tid"] != tenant:
        raise ValueError("The token is from another directory")
    # A person's token from the same directory names the same audience; this tells them apart.
    if claims["azp"] != agent:
        raise ValueError("The token was issued to another application")
    roles = claims.get("roles")
    return (
        frozenset(r for r in roles if isinstance(r, str))
        if isinstance(roles, list)
        else (frozenset())
    )


class EntraAgent:
    def __init__(
        self,
        tenant_id: str,
        api_client_id: str,
        agent_client_id: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.tenant_id, self.api_client_id = tenant_id, api_client_id
        self.agent_client_id = agent_client_id
        self._transport = transport
        self._token, self._good_until = "", 0.0
        self._keys: dict = {}
        self._keys_at = float("-inf")

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=10)

    async def token(self) -> str:
        """The agent's access token, kept until shortly before it expires."""
        if time.monotonic() < self._good_until:
            return self._token
        form = {
            "client_id": self.agent_client_id,
            "grant_type": "client_credentials",
            "scope": f"api://{self.api_client_id}/.default",
        }
        try:
            async with self._http() as http:
                answer = await http.post(
                    f"{AUTHORITY}/{self.tenant_id}/oauth2/v2.0/token",
                    data=form | await credential(http),
                )
            said = answer.json()
            if answer.status_code != 200:
                raise ValueError(
                    f"Entra answered {said.get('error')} {said.get('error_codes', '')}"
                )
            token, lasts = said["access_token"], int(said["expires_in"])
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("The agent got no token: %s: %s", type(e).__name__, e)
            raise NoAgentToken from e
        self._token, self._good_until = token, time.monotonic() + lasts - RENEW_BEFORE
        return token

    async def granted(self, token: str) -> frozenset:
        """What a token presented to the API grants, or NotTheAgent."""
        try:
            key = await self._key(jwt.get_unverified_header(token)["kid"])
            return check(
                token,
                key,
                audience=self.api_client_id,
                issuer=f"{AUTHORITY}/{self.tenant_id}/v2.0",
                tenant=self.tenant_id,
                agent=self.agent_client_id,
            )
        except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as e:
            log.warning("Refused an agent token: %s: %s", type(e).__name__, e)
            raise NotTheAgent from e

    async def _key(self, kid: str):
        if kid not in self._keys and time.monotonic() - self._keys_at > KEYS_AGAIN_AFTER:
            async with self._http() as http:
                answer = await http.get(f"{AUTHORITY}/{self.tenant_id}/discovery/v2.0/keys")
            answer.raise_for_status()
            self._keys = {k.key_id: k.key for k in jwt.PyJWKSet.from_dict(answer.json()).keys}
            # Only now: calls made meanwhile must fetch the keys too, not be refused.
            self._keys_at = time.monotonic()
        return self._keys[kid]


class LocalAgent:
    """The same token, issued and checked inside this process."""

    ISSUER, AUDIENCE, AGENT, TENANT = "local", "maintenance-api", "agent", "local"
    LASTS = timedelta(minutes=15)

    def __init__(self) -> None:
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    async def token(self) -> str:
        now = datetime.now(UTC)
        claims = {
            "iss": self.ISSUER,
            "aud": self.AUDIENCE,
            "tid": self.TENANT,
            "azp": self.AGENT,
            "roles": [READ_FINDINGS, PROPOSE_DRAFTS],
            "iat": now,
            "exp": now + self.LASTS,
        }
        return jwt.encode(claims, self._key, algorithm="RS256")

    async def granted(self, token: str) -> frozenset:
        try:
            return check(
                token,
                self._key.public_key(),
                audience=self.AUDIENCE,
                issuer=self.ISSUER,
                tenant=self.TENANT,
                agent=self.AGENT,
            )
        except (jwt.PyJWTError, ValueError) as e:
            raise NotTheAgent from e


def make_agent_identity(settings) -> EntraAgent | LocalAgent:
    needed = (settings.entra_tenant_id, settings.entra_client_id, settings.entra_agent_client_id)
    return EntraAgent(*needed) if all(needed) else LocalAgent()
