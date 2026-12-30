# Sign-in, roles and agent credentials: design

Approved by Kiley 2026-12-24. Terms are those of [CONTEXT.md](../../../CONTEXT.md).

## Intent

The service gains Microsoft sign-in, three roles, and an agent with its own credentials that can draft work orders and is refused if it tries to approve one. A visitor can still try everything without an account.

## What people see

- **Try it as Viewer, Planner or Admin.** A guest starts as Planner in a private copy of the data, as visitors do today, and switches roles in the page's header.
- **Sign in with Microsoft.** People in the project's own Microsoft Entra directory sign in and share one team workspace. Their role comes from Entra; the page cannot change it.
- A refused action says which role it needs.

## Roles

Only a planner decides drafts. An admin runs the system and cannot approve a repair.

| Action | Viewer | Planner | Admin | Agent |
| --- | --- | --- | --- | --- |
| Read findings, guidance and drafts | Yes | Yes | Yes | Yes |
| Start a run of the agent | No | Yes | No | No |
| Switch the owner | No | Yes | Yes | No |
| Create draft work orders | No | No | No | Yes |
| Approve, edit or reject a draft | No | Yes | No | No |
| Read the activity log | No | No | Yes | No |
| Reset the workspace | No | No | Yes | No |

The server checks the role on every call; the page leaving a button out is a courtesy. The activity log records who did what, refused attempts included.

## The agent's credentials

Today the agent carries the visitor's workspace cookie, and the API would accept that cookie on an approval. The client has no approve method, but nothing on the server stops the call.

1. The agent gets a short-lived access token from Microsoft Entra with the OAuth 2.0 client credentials flow.
2. The token carries roles assigned to the agent: read findings, propose drafts.
3. The agent sends the token with the ID of its run. The token says who is calling; the run says which workspace it may touch.
4. The API checks signature, issuer, audience, expiry and roles. An approval sent with the token gets a 403.

Preferred: no client secret, with Entra trusting the identity Google Cloud gives the service. Fallback: a secret in Secret Manager.

## Non-goals

SAML, SCIM, public sign-up, sign-in for other organizations, and OAuth on any other project's server.

## Anti-goals

- A visitor meeting a sign-in wall.
- Anything other than a planner deciding a draft.

## Approaches

1. **Extend this service (chosen).** The roles have real work to separate and the deploy pipeline exists. Guest mode has to be kept beside sign-in.
2. **OAuth on another project's MCP server.** Smaller, but it has almost no roles to enforce.
3. **A new identity demonstration.** Room for SCIM, but nothing real to protect.

## Technical calls

- OpenID Connect, authorization code flow with PKCE.
- Sessions in Postgres for eight hours. The browser holds a random token; the database stores its hash.
- A person's Entra ID and display name are stored. Email addresses are not.
- Roles are assigned to people directly, because assigning groups to an app needs a paid Entra plan.
- If Entra is unreachable, guests can still read and decide drafts; a new run fails with a clear message.

## Order of work

One pull request each, all passing the tests and the eval gate.

1. Roles for guests, the activity log, and a test for every cell of the table.
2. Microsoft sign-in, tested against a stand-in identity provider so CI never depends on Microsoft.
3. The agent's credentials.
4. README, decision records and the case study.

Until step 3, the planner's role also carried "create draft work orders", because the agent still acted with the planner's cookie. Step 3 removed it.
