# Microsoft Sign-in Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** People in the project's Entra directory sign in, share one team workspace, and act in the role Entra gives them. Guests notice nothing.

**Architecture:** `/sign-in` sends the browser to Entra; `/auth/callback` swaps the code for an ID token, checks it, and stores a sign-in for eight hours. A sign-in's cookie token is looked up by the same function that finds a guest's workspace, so the API, the page and the agent's runs need no second path. The service proves itself to Entra with the identity Google Cloud gives it, so no client secret exists.

**Tech Stack:** FastAPI, httpx, PyJWT (new), SQLAlchemy 2, Alembic.

**Spec:** `docs/superpowers/specs/2026-12-24-sign-in-and-roles-design.md` (step 2).

## Global Constraints

- Everything in the Global Constraints of `2026-12-24-guest-roles.md` holds.
- With the Entra settings unset, there is no sign-in link and the routes answer 404. Guests, CI and the eval gate never depend on Microsoft.
- Tests use a stand-in for Entra that signs real tokens with its own key.
- A person's Entra ID and display name are stored; the email address is not.
- A role comes only from the token. Nothing on the page or in the API changes it.

## Review Focus

1. A token that is forged, expired, for another app, from another directory, or replayed with the wrong nonce: expect no sign-in.
2. Someone with no role, or with two: expect a refusal that says so.
3. A sign-in that has run out: expect the guest workspace the person had before, not a new one.
4. A signed-in viewer calling the API directly: expect the same refusals a guest viewer gets, and 403 on switching the role.
5. The team workspace after a quiet week: expect it kept, while idle guest workspaces go.

## Tasks

- [x] **Task 1: Tables.** Migration `0004` adds `workspaces.team` with one team workspace at most, `sign_ins`, and `activity.person`.
- [x] **Task 2: Entra.** `entra.py`: `Entra.start() -> Attempt`, `Entra.sign_in_url(attempt) -> str`, `Entra.redeem(code, attempt) -> Person`; raises `NotSignedIn(reason)`. Tested against the stand-in for every case in Review Focus 1 and 2.
- [x] **Task 3: Sign-ins.** `find_workspace` accepts a sign-in's token; `Workspace.acting_role` and `Workspace.person` say who is acting. `deps.caller_token` prefers a sign-in that still holds over the guest cookie.
- [x] **Task 4: Page.** `/sign-in`, `/auth/callback`, `/sign-out`; the header names the person and their role; the log names people.
- [x] **Task 5: Deploy and words.** The three settings in the deploy step, README, decision record, vocabulary.

Outside the code: a federated credential on the Entra app, naming the service's Google service account; the migration on the service's database before the merge.
