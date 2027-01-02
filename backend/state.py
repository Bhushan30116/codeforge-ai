"""State and structured output schemas for CodeForge AI."""

from typing import Any, Optional, TypedDict
from pydantic import BaseModel, Field


class ArchitecturePlan(BaseModel):
    """Structured output schema for the Architect node."""

    summary: str = Field(
        ...,
        description="High-level summary of the module design and approach.",
    )
    function_signatures: list[str] = Field(
        ...,
        description="List of Python function or class signatures to implement.",
    )
    edge_cases: list[str] = Field(
        default_factory=list,
        description="Key edge cases and error conditions that the code and tests must handle.",
    )
    dependencies: list[str] = Field(
        default_factory=list,
        description="Python standard-library modules required.",
    )


class TestOutput(BaseModel):
    """Structured output schema for the independent Test Writer node."""

    test_code: str = Field(
        ...,
        description="Complete pytest unit test suite for test_solution.py (importing from `solution`).",
    )


class SolutionOutput(BaseModel):
    """Structured output schema for the Coder node."""

    solution_code: str = Field(
        ...,
        description="Complete Python implementation to be saved as solution.py.",
    )


class AgentState(TypedDict, total=False):
    """Shared state passed through every node in the LangGraph workflow."""

    # User input & Human-in-the-Loop (HITL) feedback
    requirement: str
    human_feedback: Optional[str]

    # Guardrail status
    guardrail_passed: bool
    error_message: Optional[str]

    # Architect output
    plan: Optional[ArchitecturePlan]

    # Independent Test Writer & Coder outputs
    test_code: str
    solution_code: str
    iterations: int
    attempt_history: list[dict[str, Any]]

    # Sandbox Tester output
    tests_passed: bool
    test_output: str
    sandbox_mode: str

    # Cost / Observability
    total_tokens: int
    stage_timings: dict[str, float]

    # Documenter output
    readme_md: str
