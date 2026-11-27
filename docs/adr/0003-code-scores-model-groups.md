# Code calculates the priority score; the model groups and explains

A priority score for each inspection finding is calculated in code from its severity and its turbine's lost production. The model groups findings into draft work orders and writes the reasoning a maintenance planner reads. Letting the model judge priority on its own was the alternative; it is simpler to build, but its ranking could not be tested exactly and could change between runs.

## Consequences

- The score is deterministic, so it gets ordinary unit tests; the eval only has to judge the model's grouping and explanations.
- When the planner disagrees with an order, the disagreement points either at the scoring rule or at the model's grouping, never at an opaque mix of both.
