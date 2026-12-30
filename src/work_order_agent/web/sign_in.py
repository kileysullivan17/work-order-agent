"""Signing in with Microsoft, and out again. Guests never come here."""

import secrets
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse

from ..entra import FAILED, Attempt, Entra, NotSignedIn
from ..settings import get_settings
from ..workspaces import SIGN_IN_COOKIE, SIGN_IN_LASTS, end_sign_in, keep_sign_in
from .page import back

router = APIRouter(include_in_schema=False)

ATTEMPT_COOKIE, ATTEMPT_PATH, ATTEMPT_SECONDS = "sign_in_attempt", "/auth", 600


def set_up(request: Request) -> Entra:
    if request.app.state.entra is None or request.app.state.sessions is None:
        raise HTTPException(404)
    return request.app.state.entra


SetUp = Annotated[Entra, Depends(set_up)]


def set_cookie(response, name: str, value: str, seconds: int, path: str = "/") -> None:
    """Lax, so the cookie comes along when Entra sends the browser back, and stays off
    forms posted from other sites.
    """
    response.set_cookie(
        name,
        value,
        max_age=seconds,
        path=path,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
    )


@router.get("/sign-in")
def go_to_entra(request: Request, entra: SetUp):
    if request.url.netloc != urlsplit(entra.origin).netloc:
        # The service answers to more than one name; the attempt's cookie must be set
        # under the one Entra sends people back to.
        return RedirectResponse(f"{entra.origin}/sign-in", status_code=303)
    attempt = entra.start()
    response = RedirectResponse(entra.sign_in_url(attempt), status_code=303)
    set_cookie(response, ATTEMPT_COOKIE, attempt.to_cookie(), ATTEMPT_SECONDS, ATTEMPT_PATH)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/auth/callback")
async def come_back(
    request: Request,
    entra: SetUp,
    code: str | None = None,
    state: str | None = None,
    kept: Annotated[str | None, Cookie(alias=ATTEMPT_COOKIE)] = None,
):
    """Entra sends the browser here with a one-time code, or with no code if it refused."""
    attempt = Attempt.from_cookie(kept)
    try:
        if not (code and state and attempt) or not secrets.compare_digest(
            state.encode(), attempt.state.encode()
        ):
            raise NotSignedIn(FAILED)
        person = await entra.redeem(code, attempt)
    except NotSignedIn as e:
        response = back(e.reason)
    else:
        sessions, now = request.app.state.sessions, datetime.now(UTC)
        token = await run_in_threadpool(keep_sign_in, sessions, person, now)
        response = back()
        set_cookie(response, SIGN_IN_COOKIE, token, int(SIGN_IN_LASTS.total_seconds()))
    response.delete_cookie(ATTEMPT_COOKIE, path=ATTEMPT_PATH)
    return response


@router.post("/sign-out")
def sign_out(
    request: Request,
    entra: SetUp,
    token: Annotated[str | None, Cookie(alias=SIGN_IN_COOKIE)] = None,
):
    """End the sign-in here. The person stays signed in at Microsoft."""
    if token:
        end_sign_in(request.app.state.sessions, token)
    response = back()
    response.delete_cookie(SIGN_IN_COOKIE)
    return response
