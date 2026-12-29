# People sign in through Microsoft Entra ID, and the service holds no client secret

Anyone may still try every role as a guest. People in the project's Entra directory can also sign in, and then their role comes from Entra and cannot be switched here. The service runs the OpenID Connect authorization code flow with PKCE itself, checks the ID token, and keeps its own sign-in for eight hours. A hosted sign-in product, or a proxy in front of the service, would be less code, but either one puts a wall in front of guests or hides the checks this project is meant to show.

To swap a code for a token the service must prove which app it is. A client secret would be one more value to store, rotate and leak. The app registration trusts the identity token Google Cloud gives the service's own service account, the same idea the deploy already uses between GitHub and Google Cloud.

## Consequences

- The token is checked for signature, issuer, audience, directory, expiry and nonce, and a test fails if any of these checks is removed.
- A role is read when the person signs in. Taking a role away in Entra takes effect here at their next sign-in, at most eight hours later.
- Signing out ends the sign-in here, not at Microsoft.
- If Entra cannot be reached, nobody new can sign in. Guests, tests and the eval gate do not notice.
- Sign-in works only at the registered address, and not at the address of a revision under test.
