# The agent has credentials of its own, and the server refuses its approvals

The agent used to act with the planner's workspace cookie. Its client had no call for an approval, but the API would have accepted one: the only thing between the agent and a booked repair was code on the agent's own side. Now the agent sends its own access token, from Microsoft Entra ID through the OAuth 2.0 client credentials flow, and the API gives that token two things to do: read, and propose drafts.

The token is the same for every run, so it cannot say which workspace it is for. The agent sends its run's ID beside it, and the API opens only that run's workspace, only while the run is open. Issuing a token for each run would need an authorization server of our own.

## Consequences

- A planner can no longer create a draft through the API. Only the agent proposes; only a planner decides.
- An approval with the agent's token is refused whatever roles Entra has given it, because the role table in code has no such line. The refusal is logged.
- A token sent beside a planner's cookie counts as the agent's. A bad token is refused, not ignored in favor of the cookie.
- If Entra cannot be reached and no token is still good, a new run fails with a clear message. Deciding drafts still works.
- The agent runs inside the same service as the API, under the same Google identity. This keeps a misled model, or a mistake in the agent's code, from approving a repair. It would not stop someone who had taken over the service itself; running the agent as a separate service would be the next step.
