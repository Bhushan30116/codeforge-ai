"""LangGraph multi-agent workflow for CodeForge AI.

Pipeline:
    START -> guardrail -> architect -> [HITL pause] -> test_writer -> coder -> tester
                                                                        ^         |
                                                                        | (retry) v
                                                                      documenter -> END
"""

import difflib
import os
import re
import time
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend.prompts import (
    ARCHITECT_SYSTEM_PROMPT,
    CODER_SYSTEM_PROMPT,
    DOCUMENTER_SYSTEM_PROMPT,
    TEST_WRITER_SYSTEM_PROMPT,
)
from backend.sandbox import run_tests_with_metadata
from backend.state import AgentState, ArchitecturePlan, SolutionOutput, TestOutput

load_dotenv()

MAX_RETRIES = 3
LLM_TIMEOUT_SECONDS = int(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
SANDBOX_TIMEOUT_SECONDS = int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "20"))

UNSAFE_PATTERNS = [
    r"\brm\s+-rf\b",
    r"\breverse\s+shell\b",
    r"\bkeylogger\b",
    r"\bransomware\b",
    r"\bexploit\b",
    r"\bddos\b",
]


def get_llm(temperature: float = 0.1) -> ChatGoogleGenerativeAI:
    """Create the LLM client lazily with an explicit per-call timeout."""
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    return ChatGoogleGenerativeAI(
        model=model_name,
        temperature=temperature,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=1,
    )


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


def _extract_tokens(raw_msg) -> int:
    """Safely extract total_tokens from a LangChain AIMessage's usage_metadata."""
    usage = getattr(raw_msg, "usage_metadata", None) or {}
    return int(usage.get("total_tokens", 0) or 0)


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
    t0 = time.perf_counter()
    llm = get_llm(temperature=0.1).with_structured_output(ArchitecturePlan, include_raw=True)

    user_prompt = f"Feature Requirement:\n{state['requirement']}"
    if state.get("human_feedback"):
        user_prompt += f"\n\nHuman Feedback to Incorporate:\n{state['human_feedback']}"

    res = llm.invoke([
        SystemMessage(content=ARCHITECT_SYSTEM_PROMPT),
        HumanMessage(content=user_prompt),
    ])
    elapsed = round(time.perf_counter() - t0, 2)
    timings = dict(state.get("stage_timings") or {})
    timings["architect"] = elapsed
    tokens = state.get("total_tokens", 0) + _extract_tokens(res.get("raw"))
    return {
        "plan": res["parsed"],
        "iterations": 0,
        "attempt_history": [],
        "total_tokens": tokens,
        "stage_timings": timings,
    }


def test_writer_node(state: AgentState) -> dict:
    """Node 3: Independently write `test_solution.py` from the ArchitecturePlan ONLY."""
    t0 = time.perf_counter()
    llm = get_llm(temperature=0.1).with_structured_output(TestOutput, include_raw=True)
    plan: ArchitecturePlan = state["plan"]

    prompt_parts = [
        f"Feature Requirement:\n{state['requirement']}",
        f"\nApproved Architecture Plan:\n{plan.model_dump_json(indent=2)}",
    ]
    if state.get("human_feedback"):
        prompt_parts.append(f"\nHuman Approval Notes:\n{state['human_feedback']}")

    res = llm.invoke([
        SystemMessage(content=TEST_WRITER_SYSTEM_PROMPT),
        HumanMessage(content="\n".join(prompt_parts)),
    ])
    elapsed = round(time.perf_counter() - t0, 2)
    timings = dict(state.get("stage_timings") or {})
    timings["test_writer"] = elapsed
    tokens = state.get("total_tokens", 0) + _extract_tokens(res.get("raw"))
    return {
        "test_code": _strip_code_fences(res["parsed"].test_code),
        "total_tokens": tokens,
        "stage_timings": timings,
    }


def coder_node(state: AgentState) -> dict:
    """Node 4: Implement `solution.py` (and self-correct against independent pytest failures)."""
    t0 = time.perf_counter()
    llm = get_llm(temperature=0.1).with_structured_output(SolutionOutput, include_raw=True)
    plan: ArchitecturePlan = state["plan"]
    current_attempt = state.get("iterations", 0) + 1
    prev_solution = state.get("solution_code", "")

    prompt_parts = [
        f"Feature Requirement:\n{state['requirement']}",
        f"\nApproved Architecture Plan:\n{plan.model_dump_json(indent=2)}",
        f"\nIndependent Test Suite (`test_solution.py`) your code must pass:\n{state.get('test_code', '')}",
    ]

    if state.get("human_feedback"):
        prompt_parts.append(f"\nHuman Approval Notes:\n{state['human_feedback']}")

    if current_attempt > 1 and state.get("test_output"):
        prompt_parts.append(
            f"\nPrevious Attempt (#{current_attempt - 1}) FAILED.\n"
            f"Pytest Output:\n{state['test_output']}\n\n"
            f"Previous solution.py:\n{prev_solution}\n\n"
            "Fix the exact syntax or logic error in `solution.py` and return complete, valid Python."
        )

    res = llm.invoke([
        SystemMessage(content=CODER_SYSTEM_PROMPT),
        HumanMessage(content="\n".join(prompt_parts)),
    ])
    new_solution = _strip_code_fences(res["parsed"].solution_code)
    tokens = state.get("total_tokens", 0) + _extract_tokens(res.get("raw"))

    diff_text = ""
    if current_attempt > 1 and prev_solution:
        diff_lines = difflib.unified_diff(
            prev_solution.splitlines(),
            new_solution.splitlines(),
            fromfile=f"solution_attempt_{current_attempt - 1}.py",
            tofile=f"solution_attempt_{current_attempt}.py",
            lineterm="",
        )
        diff_text = "\n".join(diff_lines)

    elapsed = round(time.perf_counter() - t0, 2)
    timings = dict(state.get("stage_timings") or {})
    timings[f"coder_attempt_{current_attempt}"] = elapsed

    history = list(state.get("attempt_history") or [])
    history.append({
        "attempt": current_attempt,
        "solution_code": new_solution,
        "diff": diff_text,
        "passed": None,
        "test_output": "",
        "elapsed_s": elapsed,
    })

    return {
        "solution_code": new_solution,
        "iterations": current_attempt,
        "attempt_history": history,
        "total_tokens": tokens,
        "stage_timings": timings,
    }


def tester_node(state: AgentState) -> dict:
    """Node 5: Run generated code & independent tests inside the isolated sandbox."""
    t0 = time.perf_counter()
    passed, output, sandbox_mode = run_tests_with_metadata(
        solution_code=state["solution_code"],
        test_code=state["test_code"],
        timeout_seconds=SANDBOX_TIMEOUT_SECONDS,
    )
    elapsed = round(time.perf_counter() - t0, 2)
    timings = dict(state.get("stage_timings") or {})
    timings[f"tester_attempt_{state.get('iterations', 1)}"] = elapsed

    history = list(state.get("attempt_history") or [])
    if history:
        history[-1] = {**history[-1], "passed": passed, "test_output": output, "sandbox_mode": sandbox_mode}

    return {
        "tests_passed": passed,
        "test_output": output,
        "sandbox_mode": sandbox_mode,
        "attempt_history": history,
        "stage_timings": timings,
    }


def documenter_node(state: AgentState) -> dict:
    """Node 6: Generate a clean README.md for the final deliverable."""
    t0 = time.perf_counter()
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
    elapsed = round(time.perf_counter() - t0, 2)
    timings = dict(state.get("stage_timings") or {})
    timings["documenter"] = elapsed
    tokens = state.get("total_tokens", 0) + _extract_tokens(response)
    return {"readme_md": str(content), "total_tokens": tokens, "stage_timings": timings}


# ---------------------------------------------------------------------------
# Conditional Edge Routers
# ---------------------------------------------------------------------------

def route_after_guardrail(state: AgentState) -> str:
    """Stop early at END if input failed guardrail checks; otherwise proceed to Architect."""
    return "architect" if state.get("guardrail_passed") else END


def route_after_tester(state: AgentState) -> str:
    """ReAct-style retry loop: route back to Coder on failure if retries remain, else Documenter."""
    if not state.get("tests_passed", False) and state.get("iterations", 0) < MAX_RETRIES:
        return "coder"
    return "documenter"


# ---------------------------------------------------------------------------
# Graph Assembly
# ---------------------------------------------------------------------------

def build_graph():
    """Compile the CodeForge AI StateGraph with MemorySaver HITL checkpointing."""
    builder = StateGraph(AgentState)

    builder.add_node("guardrail", guardrail_node)
    builder.add_node("architect", architect_node)
    builder.add_node("test_writer", test_writer_node)
    builder.add_node("coder", coder_node)
    builder.add_node("tester", tester_node)
    builder.add_node("documenter", documenter_node)

    builder.add_edge(START, "guardrail")
    builder.add_conditional_edges(
        "guardrail",
        route_after_guardrail,
        {"architect": "architect", END: END},
    )
    builder.add_edge("architect", "test_writer")
    builder.add_edge("test_writer", "coder")
    builder.add_edge("coder", "tester")
    builder.add_conditional_edges(
        "tester",
        route_after_tester,
        {"coder": "coder", "documenter": "documenter"},
    )
    builder.add_edge("documenter", END)

    checkpointer = MemorySaver()
    return builder.compile(checkpointer=checkpointer, interrupt_after=["architect"])


codeforge_graph = build_graph()
