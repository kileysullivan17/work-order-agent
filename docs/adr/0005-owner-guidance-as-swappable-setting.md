# Each owner's operating guidance is a swappable setting, applied in code

Turbine owners share the five severity levels but differ on what each level requires. The agent reads the operating guidance for the turbine's owner from a setting and applies it as hard rules in code (for example, a level 5 finding forces a stop-the-turbine work order), before the model groups and explains. Ignoring guidance, or hard-coding one owner's, were the alternatives; both are simpler, but tailoring one product to each customer's rules is the core of deployment work, and Kiley met the same problem in the Anomaly Upload Validator, which converts one standard into each client's requirements.

## Consequences

- Version one ships with invented owners' guidance only. No real client's guidance, thresholds or wording is used, under the same redaction rules as the Validator.
- The eval includes cases where the same finding should produce different draft work orders under two owners' guidance.
