# Agent Credentials Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The agent calls the maintenance API as itself, and the server refuses it an approval.

**Architecture:** `agent_identity.py` gets and checks the agent's token, from Entra when the agent is registered there and from the process itself when it is not. `deps.agent_call` recognizes the token, and the run's ID opens one workspace. The role table gains the agent.

**Tech Stack:** FastAPI, httpx, PyJWT.

**Spec:** `docs/superpowers/specs/2026-12-24-sign-in-and-roles-design.md` (step 3).

## Global Constraints

- No client secret. No migration. Tests never call Microsoft.
- With `ENTRA_AGENT_CLIENT_ID` unset everything still works, through the same checks.

## Review Focus

1. The agent's token on an approval, with any roles in it: 403, logged, nothing decided.
2. The planner's cookie beside the agent's token, or beside a bad token: the cookie does not count.
3. A run of another workspace, a finished run, no run: nothing opens.
4. A person's ID token sent as the agent's: refused.
5. Entra refusing a token: the run fails with a message and decisions still work.

## Tasks

- [x] **Task 1: The agent's token.** `EntraAgent` and `LocalAgent`, each with `token() -> str` and `granted(token) -> frozenset`.
- [x] **Task 2: The API.** `agent_call`, `agent_workspace`, and `CREATE_DRAFT` for the agent alone.
- [x] **Task 3: Runs.** `advance` sends the token and run ID in place of the cookie.
- [x] **Task 4: Words.** README, decision record 7, vocabulary.

Outside the code, in Entra: an app registration for the agent, two application roles on the existing registration, and those roles granted to the agent.
