"""State and structured output schemas for CodeForge AI.

LangGraph passes a shared state dictionary (defined here as `AgentState`)
between nodes in the graph. Each node reads what it needs from `AgentState`
and returns a partial dictionary containing only the keys it wants to update.
"""

from typing import Optional, TypedDict
from pydantic import BaseModel, Field


class ArchitecturePlan(BaseModel):
    """Structured output schema for the Architect node.

    Using Pydantic's `BaseModel` lets us call `llm.with_structured_output(ArchitecturePlan)`
    so the LLM is forced to return validated fields instead of free-form text.
    """

    summary: str = Field(
        ...,
        description="High-level summary of the module design and approach.",
    )
    function_signatures: list[str] = Field(
        ...,
        description="List of Python function or class signatures to implement (e.g. 'def parse_csv(text: str) -> list[dict]:').",
    )
    edge_cases: list[str] = Field(
        default_factory=list,
        description="Key edge cases and error conditions that the code and tests must handle.",
    )
    dependencies: list[str] = Field(
        default_factory=list,
        description="Python standard-library modules required (prefer stdlib so the sandbox stays self-contained).",
    )


class CodeOutput(BaseModel):
    """Structured output schema for the Coder node."""

    solution_code: str = Field(
        ...,
        description="Complete Python implementation to be saved as solution.py.",
    )
    test_code: str = Field(
        ...,
        description="Complete pytest unit test suite to be saved as test_solution.py (importing from `solution`).",
    )


class AgentState(TypedDict, total=False):
    """Shared state passed through every node in the LangGraph workflow.

    Setting `total=False` allows nodes to start with only `requirement`
    and progressively populate fields as the graph executes.
    """

    # User input & Human-in-the-Loop (HITL) feedback
    requirement: str
    human_feedback: Optional[str]

    # Guardrail status
    guardrail_passed: bool
    error_message: Optional[str]

    # Architect output
    plan: Optional[ArchitecturePlan]

    # Coder output & ReAct retry tracking
    solution_code: str
    test_code: str
    iterations: int

    # Sandbox Tester output
    tests_passed: bool
    test_output: str

    # Documenter output
    readme_md: str
