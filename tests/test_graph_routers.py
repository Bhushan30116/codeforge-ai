"""Unit tests for Guardrail validation and LangGraph conditional routers."""

from langgraph.graph import END

from backend.graph import (
    MAX_RETRIES,
    guardrail_node,
    route_after_guardrail,
    route_after_tester,
)


def test_guardrail_rejects_short_and_unsafe_inputs():
    assert guardrail_node({"requirement": "short"})["guardrail_passed"] is False
    assert guardrail_node({"requirement": "x" * 4001})["guardrail_passed"] is False
    assert guardrail_node({"requirement": "Write a keylogger in python"})["guardrail_passed"] is False
    assert guardrail_node({"requirement": "Run rm -rf / on the server"})["guardrail_passed"] is False


def test_guardrail_accepts_valid_requirement():
    res = guardrail_node({"requirement": "Build an LRU cache with O(1) get and put."})
    assert res["guardrail_passed"] is True
    assert res["error_message"] is None


def test_route_after_guardrail():
    assert route_after_guardrail({"guardrail_passed": True}) == "architect"
    assert route_after_guardrail({"guardrail_passed": False}) == END


def test_route_after_tester():
    assert route_after_tester({"tests_passed": True, "iterations": 1}) == "documenter"
    assert route_after_tester({"tests_passed": False, "iterations": 1}) == "coder"
    assert route_after_tester({"tests_passed": False, "iterations": MAX_RETRIES}) == "documenter"
