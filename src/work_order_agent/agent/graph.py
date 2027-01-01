"""The agent as a LangGraph graph.

    load -> score -> apply_guidance -> group_and_explain -> validate -> save_drafts
         -> await_planner

`validate` sends a bad answer back to `group_and_explain` once. `await_planner` is an
interrupt: the run stops there, its state kept by the checkpointer, and each planner
decision resumes it until no draft is undecided.
"""

from langgraph.graph import END, START, StateGraph

from ..settings import Settings
from .nodes import Grouping, RunState, make_nodes

NODES = (
    "load",
    "score",
    "apply_guidance",
    "group_and_explain",
    "validate",
    "save_drafts",
    "await_planner",
)


def after_validate(state: RunState) -> str:
    return "group_and_explain" if state.get("drafts") is None else "save_drafts"


def after_await_planner(state: RunState) -> str:
    return "await_planner" if state["undecided"] else END


def build_graph(client, model, checkpointer, tracer=None):
    """Compile the graph for one workspace.

    `client` is that workspace's MaintenanceClient, `model` the grouping model with
    structured output (or None, which is treated as a failed model call), `checkpointer`
    where LangGraph keeps the run between the planner's decisions.
    """
    nodes = make_nodes(client, model, tracer)
    graph = StateGraph(RunState)
    for name in NODES:
        graph.add_node(name, nodes[name])
    graph.add_edge(START, "load")
    for here, there in zip(NODES[:4], NODES[1:5], strict=True):
        graph.add_edge(here, there)
    graph.add_conditional_edges("validate", after_validate, ["group_and_explain", "save_drafts"])
    graph.add_edge("save_drafts", "await_planner")
    graph.add_conditional_edges("await_planner", after_await_planner, ["await_planner", END])
    return graph.compile(checkpointer=checkpointer)


def make_model(settings: Settings):
    """The grouping model with structured output, or None when there is none to call.

    The model is a setting. Its answer has to fit `Grouping`, which has no field for a
    score or an order, so there is nothing for the model to set them with. That holds
    whichever provider is called, and so does the check of its answer in `validate`.
    """
    if settings.model_provider == "bedrock":
        from .bedrock import make_bedrock_chat

        return make_bedrock_chat(settings).with_structured_output(Grouping, include_raw=True)
    if not settings.anthropic_api_key:
        return None
    from langchain_anthropic import ChatAnthropic

    chat = ChatAnthropic(
        model=settings.grouping_model,
        api_key=settings.anthropic_api_key,
        max_tokens=8000,
        timeout=90,
        max_retries=1,
    )
    return chat.with_structured_output(Grouping, include_raw=True)
