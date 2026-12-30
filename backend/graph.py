"""LangGraph multi-agent workflow for CodeForge AI.

Key LangGraph concepts demonstrated here:
- StateGraph: A directed graph where every node reads/updates a shared `AgentState`.
- Nodes: Plain Python functions taking `state: AgentState` and returning a dict of updates.
- Conditional Edges: Router functions that inspect `state` to decide the next node.
- MemorySaver + `interrupt_before`: Checkpoints state so execution can pause for
  Human-in-the-Loop (HITL) approval before running the Coder node.
"""

import os
import re
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.prompts import (
    ARCHITECT_SYSTEM_PROMPT,
    CODER_SYSTEM_PROMPT,
    DOCUMENTER_SYSTEM_PROMPT,
)
from backend.sandbox import run_tests_in_sandbox
from backend.state import AgentState, ArchitecturePlan, CodeOutput

load_dotenv()

MAX_RETRIES = 3

# Simple guardrail patterns to reject obviously unsafe or out-of-scope requests
UNSAFE_PATTERNS = [
    r"\brm\s+-rf\b",
    r"\breverse\s+shell\b",
    r"\bkeylogger\b",
    r"\bransomware\b",
    r"\bexploit\b",
    r"\bddos\b",
]


def get_llm(temperature: float = 0.1) -> ChatGoogleGenerativeAI:
    """Create the LLM client lazily so importing this module doesn't require an API key."""
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    return ChatGoogleGenerativeAI(model=model_name, temperature=temperature)


# ---------------------------------------------------------------------------
# Graph Nodes
# ---------------------------------------------------------------------------

def guardrail_node(state: AgentState) -> dict:
    """Node 1: Validate user input length and basic safety before invoking any LLM."""
    requirement = (state.get("requirement") or "").strip()

    if len(requirement) < 10:
        return {
            "guardrail_passed": False,
            "error_message": "Requirement is too short. Please describe the feature in at least 10 characters.",
        }
    if len(requirement) > 4000:
        return {
            "guardrail_passed": False,
            "error_message": "Requirement exceeds the 4,000-character limit.",
        }

    for pattern in UNSAFE_PATTERNS:
        if re.search(pattern, requirement, flags=re.IGNORECASE):
            return {
                "guardrail_passed": False,
                "error_message": "Requirement flagged by safety guardrail.",
            }

    return {"guardrail_passed": True, "error_message": None}


def architect_node(state: AgentState) -> dict:
    """Node 2: Design a structured `ArchitecturePlan` using Pydantic structured output."""
    llm = get_llm(temperature=0.1).with_structured_output(ArchitecturePlan)

    user_prompt = f"Feature Requirement:\n{state['requirement']}"
    if state.get("human_feedback"):
        user_prompt += f"\n\nHuman Feedback to Incorporate:\n{state['human_feedback']}"

    plan = llm.invoke([
        SystemMessage(content=ARCHITECT_SYSTEM_PROMPT),
        HumanMessage(content=user_prompt),
    ])
    return {"plan": plan, "iterations": 0}


def _strip_code_fences(code: str) -> str:
    """Remove accidental markdown ```python ... ``` fences from LLM code output."""
    text = code.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def coder_node(state: AgentState) -> dict:
    """Node 3: Generate `solution.py` and `test_solution.py`, or self-correct from pytest errors."""
    llm = get_llm(temperature=0.1).with_structured_output(CodeOutput)
    plan: ArchitecturePlan = state["plan"]
    current_attempt = state.get("iterations", 0) + 1

    prompt_parts = [
        f"Feature Requirement:\n{state['requirement']}",
        f"\nApproved Architecture Plan:\n{plan.model_dump_json(indent=2)}",
    ]

    if state.get("human_feedback"):
        prompt_parts.append(f"\nHuman Approval Notes:\n{state['human_feedback']}")

    # ReAct-style self-correction: feed previous code + pytest failure back to the Coder
    if current_attempt > 1 and state.get("test_output"):
        prompt_parts.append(
            f"\nPrevious Attempt (#{current_attempt - 1}) FAILED.\n"
            f"Error Output:\n{state['test_output']}\n\n"
            f"Previous solution.py:\n{state.get('solution_code', '')}\n\n"
            f"Previous test_solution.py:\n{state.get('test_code', '')}\n\n"
            "Fix the exact syntax or logic error and return complete, valid Python for both files."
        )

    code_output = llm.invoke([
        SystemMessage(content=CODER_SYSTEM_PROMPT),
        HumanMessage(content="\n".join(prompt_parts)),
    ])

    return {
        "solution_code": _strip_code_fences(code_output.solution_code),
        "test_code": _strip_code_fences(code_output.test_code),
        "iterations": current_attempt,
    }


def tester_node(state: AgentState) -> dict:
    """Node 4: Run generated code & tests inside the isolated pytest sandbox."""
    passed, output = run_tests_in_sandbox(
        solution_code=state["solution_code"],
        test_code=state["test_code"],
        timeout_seconds=10,
    )
    return {"tests_passed": passed, "test_output": output}


def documenter_node(state: AgentState) -> dict:
    """Node 5: Generate a clean README.md for the final deliverable."""
    llm = get_llm(temperature=0.2)
    plan: ArchitecturePlan = state["plan"]

    user_prompt = (
        f"Requirement:\n{state['requirement']}\n\n"
        f"Architecture Summary:\n{plan.summary}\n"
        f"Functions:\n{plan.function_signatures}\n\n"
        f"Tests Passed: {state.get('tests_passed', False)} "
        f"(after {state.get('iterations', 0)} attempt(s))\n\n"
        f"Final solution.py:\n```python\n{state.get('solution_code', '')}\n```"
    )

    response = llm.invoke([
        SystemMessage(content=DOCUMENTER_SYSTEM_PROMPT),
        HumanMessage(content=user_prompt),
    ])
    content = response.content
    if isinstance(content, list):
        content = "\n".join(
            part.get("text", str(part)) if isinstance(part, dict) else str(part)
            for part in content
        )
    return {"readme_md": str(content)}


# ---------------------------------------------------------------------------
# Conditional Edge Routers
# ---------------------------------------------------------------------------

def route_after_guardrail(state: AgentState) -> str:
    """Stop early at END if input failed guardrail checks; otherwise proceed to Architect."""
    return "architect" if state.get("guardrail_passed") else END


def route_after_tester(state: AgentState) -> str:
    """ReAct retry loop: route back to Coder on failure if retries remain, else Documenter."""
    if not state.get("tests_passed", False) and state.get("iterations", 0) < MAX_RETRIES:
        return "coder"
    return "documenter"


# ---------------------------------------------------------------------------
# Graph Assembly
# ---------------------------------------------------------------------------

def build_graph():
    """Compile the CodeForge AI StateGraph with MemorySaver HITL checkpointing."""
    builder = StateGraph(AgentState)

    # Register all nodes
    builder.add_node("guardrail", guardrail_node)
    builder.add_node("architect", architect_node)
    builder.add_node("coder", coder_node)
    builder.add_node("tester", tester_node)
    builder.add_node("documenter", documenter_node)

    # Wire edges
    builder.add_edge(START, "guardrail")
    builder.add_conditional_edges(
        "guardrail",
        route_after_guardrail,
        {"architect": "architect", END: END},
    )
    builder.add_edge("architect", "coder")
    builder.add_edge("coder", "tester")
    builder.add_conditional_edges(
        "tester",
        route_after_tester,
        {"coder": "coder", "documenter": "documenter"},
    )
    builder.add_edge("documenter", END)

    # MemorySaver stores state per `thread_id`. Using `interrupt_after=["architect"]`
    # pauses once after the Architect finishes for HITL plan review, while allowing
    # the `coder <-> tester` retry loop to run up to MAX_RETRIES without re-pausing.
    checkpointer = MemorySaver()
    return builder.compile(checkpointer=checkpointer, interrupt_after=["architect"])


# Shared compiled graph instance for the FastAPI backend
codeforge_graph = build_graph()
