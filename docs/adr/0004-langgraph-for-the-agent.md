# LangGraph for the agent, not a hand-written loop

The agent is built with LangGraph. A plain Python loop over the Anthropic SDK was the alternative: easier to explain and with nothing extra to install, but the pause that waits for the maintenance planner's approval would have had to be built by hand. LangGraph has that pause built in, and it was named in five of the eighteen FDE postings read on 2026-11-25. Pydantic AI was also considered; none of the postings asked for it.

## Consequences

- The approval step uses LangGraph's built-in interrupt, so a run can stop at a draft work order and resume after the planner decides.
- Tracing stays in Langfuse, as in Ask the Spec, rather than moving to LangSmith.
- The case study should explain what LangGraph does underneath, since an interviewer may ask for the plain-loop version.
