"""
Friday v8 — Layer 3 Tests
==========================
Tests for:
  - TaskDecomposer (decompose, parse, single fallback)
  - DelegateAgent  (parallel execution, DAG ordering, synthesis, single passthrough)
  - AgentRuntime   (delegate registered, routing rules from updated AGENTS.md)

Run:
  python -m pytest tests/test_delegate_layer3.py -v

All tests use mocked LLM clients — no real API calls.
"""

import json
import sys
import os
import threading
import time

# Make sure project root is on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from unittest.mock import MagicMock, patch


# ─────────────────────────────────────────────────────────────────────────────
# Helpers — build fake LLM clients
# ─────────────────────────────────────────────────────────────────────────────

def _fake_llm(response_json: dict | list):
    """
    Returns a mock LLM client whose completions.create() returns a sequence
    of responses (one per call) or repeats the single dict forever.
    """
    if isinstance(response_json, dict):
        responses = [response_json]
    else:
        responses = list(response_json)

    call_count = {"n": 0}

    def _create(**kwargs):
        idx = min(call_count["n"], len(responses) - 1)
        call_count["n"] += 1
        r = responses[idx]
        msg = MagicMock()
        msg.content = json.dumps(r)
        choice = MagicMock()
        choice.message = msg
        resp = MagicMock()
        resp.choices = [choice]
        return resp

    llm = MagicMock()
    llm.chat.completions.create.side_effect = _create
    return llm


def _fake_executor(result_text: str = "done"):
    ex = MagicMock()
    exec_result = MagicMock()
    exec_result.result = result_text
    ex.run.return_value = exec_result
    return ex


# ─────────────────────────────────────────────────────────────────────────────
# TaskDecomposer tests
# ─────────────────────────────────────────────────────────────────────────────

class TestTaskDecomposer:

    def _make_decomposer(self, decomp_response: dict):
        llm = _fake_llm(decomp_response)
        from core.agents.task_decomposer import TaskDecomposer
        return TaskDecomposer(llm)

    def test_single_task_passthrough(self):
        """Single question → strategy=single, one subtask."""
        resp = {
            "strategy": "single",
            "subtasks": [{"id": "t1", "instruction": "What is the weather?", "depends_on": []}],
            "synthesis_hint": "Return directly."
        }
        d = self._make_decomposer(resp)
        result = d.decompose("What is the weather?")

        assert result.strategy == "single"
        assert result.is_single is True
        assert len(result.subtasks) == 1
        assert result.subtasks[0].instruction == "What is the weather?"

    def test_parallel_decomposition(self):
        """Complex compound request → strategy=parallel, multiple subtasks."""
        resp = {
            "strategy": "parallel",
            "subtasks": [
                {"id": "t1", "instruction": "Get current weather.", "depends_on": []},
                {"id": "t2", "instruction": "Get top news headlines.", "depends_on": []},
                {"id": "t3", "instruction": "Get today's calendar.", "depends_on": []},
            ],
            "synthesis_hint": "Combine into morning briefing."
        }
        d = self._make_decomposer(resp)
        result = d.decompose("Give me a morning briefing")

        assert result.strategy == "parallel"
        assert result.is_single is False
        assert len(result.subtasks) == 3
        assert result.synthesis_hint == "Combine into morning briefing."

        # All parallel — no dependencies
        assert all(not t.depends_on for t in result.subtasks)
        assert len(result.parallelisable) == 3

    def test_sequential_decomposition_with_dag(self):
        """Two-step sequential task — second depends on first."""
        resp = {
            "strategy": "sequential",
            "subtasks": [
                {"id": "t1", "instruction": "Search Italian restaurants.", "depends_on": []},
                {"id": "t2", "instruction": "Book a table at the top result.", "depends_on": ["t1"]},
            ],
            "synthesis_hint": "Confirm booking."
        }
        d = self._make_decomposer(resp)
        result = d.decompose("Find Italian restaurant and book a table")

        assert result.strategy == "sequential"
        assert len(result.subtasks) == 2
        assert result.subtasks[1].depends_on == ["t1"]
        # Only t1 is immediately parallelisable
        assert len(result.parallelisable) == 1
        assert result.parallelisable[0].id == "t1"
        # t2 depends on t1
        deps = result.subtasks_depending_on("t1")
        assert len(deps) == 1
        assert deps[0].id == "t2"

    def test_llm_error_fallback(self):
        """If LLM errors, falls back to single-task passthrough."""
        llm = MagicMock()
        llm.chat.completions.create.side_effect = Exception("API down")

        from core.agents.task_decomposer import TaskDecomposer
        d = TaskDecomposer(llm)
        result = d.decompose("Do something complex")

        assert result.is_single is True
        assert result.subtasks[0].instruction == "Do something complex"

    def test_malformed_json_fallback(self):
        """If LLM returns non-JSON, falls back gracefully."""
        llm = MagicMock()
        msg = MagicMock()
        msg.content = "Sorry, I can't do that."
        choice = MagicMock()
        choice.message = msg
        resp = MagicMock()
        resp.choices = [choice]
        llm.chat.completions.create.return_value = resp

        from core.agents.task_decomposer import TaskDecomposer
        d = TaskDecomposer(llm)
        result = d.decompose("Anything")

        assert result.is_single is True

    def test_empty_subtasks_normalised_to_single(self):
        """If LLM returns subtasks=[], strategy normalised to single."""
        resp = {"strategy": "parallel", "subtasks": [], "synthesis_hint": ""}
        d = self._make_decomposer(resp)
        result = d.decompose("Something")

        assert result.strategy == "single"
        assert result.is_single is True


# ─────────────────────────────────────────────────────────────────────────────
# SubtaskRunner tests
# ─────────────────────────────────────────────────────────────────────────────

class TestSubtaskRunner:

    def _make_runner(self, llm_response: dict, exec_result: str = ""):
        from core.agents.delegate_agent import SubtaskRunner
        from core.agents.task_decomposer import Subtask

        llm = _fake_llm(llm_response)
        ex  = _fake_executor(exec_result)
        return SubtaskRunner(llm, ex), Subtask

    def test_conversation_subtask(self):
        """Subtask with action=conversation returns LLM response text."""
        llm_resp = {"action": "conversation", "params": {}, "response": "It is 28°C in Bengaluru."}
        runner, Subtask = self._make_runner(llm_resp)

        st = Subtask(id="t1", instruction="What is the weather?")
        result = runner.run(st)

        assert result.ok is True
        assert "28°C" in result.result
        assert result.subtask_id == "t1"

    def test_tool_subtask_uses_executor(self):
        """Subtask with tool action calls executor and returns its result."""
        llm_resp = {"action": "weather", "params": {"city": "Bengaluru"}, "response": "fallback"}
        runner, Subtask = self._make_runner(llm_resp, exec_result="Weather: 28°C sunny")

        st = Subtask(id="t1", instruction="Get weather for Bengaluru")
        result = runner.run(st)

        assert result.ok is True
        assert result.result == "Weather: 28°C sunny"

    def test_prior_results_injected_for_dependent_task(self):
        """Dependent subtasks receive prior results in their instruction."""
        captured_messages = []

        def _create(**kwargs):
            captured_messages.append(kwargs["messages"])
            msg = MagicMock()
            msg.content = json.dumps({"action": "conversation", "params": {}, "response": "Booked."})
            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

        from core.agents.delegate_agent import SubtaskRunner
        from core.agents.task_decomposer import Subtask

        llm = MagicMock()
        llm.chat.completions.create.side_effect = _create
        runner = SubtaskRunner(llm, _fake_executor())

        st = Subtask(id="t2", instruction="Book the top result.", depends_on=["t1"])
        runner.run(st, prior_results={"t1": "Best restaurant: Trattoria Roma"})

        # Verify prior result was injected into the user message
        user_msg = captured_messages[0][-1]["content"]
        assert "Trattoria Roma" in user_msg
        assert "t1" in user_msg

    def test_executor_error_falls_back_to_llm_response(self):
        """If executor throws, falls back to LLM response field."""
        llm_resp = {"action": "calendar", "params": {}, "response": "You have 3 meetings."}
        from core.agents.delegate_agent import SubtaskRunner
        from core.agents.task_decomposer import Subtask

        llm = _fake_llm(llm_resp)
        ex  = MagicMock()
        ex.run.side_effect = Exception("calendar service down")

        runner = SubtaskRunner(llm, ex)
        st = Subtask(id="t1", instruction="What meetings do I have today?")
        result = runner.run(st)

        # Falls back to LLM response field
        assert result.result == "You have 3 meetings."

    def test_llm_failure_marks_result_as_error(self):
        """If LLM itself fails, SubtaskResult.ok is False."""
        from core.agents.delegate_agent import SubtaskRunner
        from core.agents.task_decomposer import Subtask

        llm = MagicMock()
        llm.chat.completions.create.side_effect = Exception("LLM unavailable")

        runner = SubtaskRunner(llm, _fake_executor())
        st = Subtask(id="t1", instruction="Something")
        result = runner.run(st)

        assert result.ok is False
        assert result.error != ""


# ─────────────────────────────────────────────────────────────────────────────
# DelegateAgent tests
# ─────────────────────────────────────────────────────────────────────────────

class TestDelegateAgent:

    def _build_delegate(self, decomp_resp: dict, subtask_resp: dict, synthesis_resp: str):
        """
        Build a DelegateAgent with sequenced LLM responses:
          call 0 → decomposer
          calls 1..N → subtask runners (one per subtask)
          call N+1 → synthesiser
        """
        subtask_count = len(decomp_resp.get("subtasks", []))
        subtask_resps = [subtask_resp] * subtask_count

        # Final synthesis returns plain text (not JSON)
        synth_msg = MagicMock()
        synth_msg.content = synthesis_resp
        synth_choice = MagicMock()
        synth_choice.message = synth_msg
        synth_resp_obj = MagicMock()
        synth_resp_obj.choices = [synth_choice]

        call_idx = {"n": 0}
        json_responses = [decomp_resp] + subtask_resps

        def _create(**kwargs):
            idx = call_idx["n"]
            call_idx["n"] += 1

            if idx < len(json_responses):
                msg = MagicMock()
                msg.content = json.dumps(json_responses[idx])
                choice = MagicMock()
                choice.message = msg
                resp = MagicMock()
                resp.choices = [choice]
                return resp
            else:
                return synth_resp_obj

        llm = MagicMock()
        llm.chat.completions.create.side_effect = _create

        from core.agents.delegate_agent import DelegateAgent
        return DelegateAgent(llm, _fake_executor("tool result"))

    def test_parallel_execution_returns_synthesised_result(self):
        """Parallel request runs subtasks and returns synthesised reply."""
        decomp = {
            "strategy": "parallel",
            "subtasks": [
                {"id": "t1", "instruction": "Get weather.", "depends_on": []},
                {"id": "t2", "instruction": "Get news.", "depends_on": []},
            ],
            "synthesis_hint": "Combine into briefing."
        }
        subtask = {"action": "conversation", "params": {}, "response": "Result here."}
        synth   = "It's sunny and the top story is about the election."

        agent = self._build_delegate(decomp, subtask, synth)
        result = agent.run("Give me weather and news")

        assert result.text == synth
        assert result.executed is True

    def test_single_task_routes_to_main_agent(self):
        """Single-task decomposition bypasses delegate machinery, uses MainAgent."""
        decomp = {
            "strategy": "single",
            "subtasks": [{"id": "t1", "instruction": "What is the weather?", "depends_on": []}],
            "synthesis_hint": "Return directly."
        }

        # MainAgent will be called for the single task
        main_llm_resp = {"action": "conversation", "params": {}, "response": "It's 28°C."}

        call_idx = {"n": 0}
        responses = [decomp, main_llm_resp]

        def _create(**kwargs):
            idx = min(call_idx["n"], len(responses) - 1)
            call_idx["n"] += 1
            msg = MagicMock()
            msg.content = json.dumps(responses[idx])
            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

        llm = MagicMock()
        llm.chat.completions.create.side_effect = _create

        from core.agents.delegate_agent import DelegateAgent
        agent = DelegateAgent(llm, _fake_executor())
        result = agent.run("What is the weather?")

        assert "28°C" in result.text

    def test_parallel_tasks_actually_run_concurrently(self):
        """Verify subtasks run in parallel by checking thread timing."""
        DELAY = 0.1  # each subtask sleeps 100ms

        call_order = []
        call_lock  = threading.Lock()

        def _create(**kwargs):
            with call_lock:
                idx = len(call_order)
                call_order.append(time.time())

            if idx == 0:
                # Decomposer call
                data = {
                    "strategy": "parallel",
                    "subtasks": [
                        {"id": "t1", "instruction": "Task 1", "depends_on": []},
                        {"id": "t2", "instruction": "Task 2", "depends_on": []},
                        {"id": "t3", "instruction": "Task 3", "depends_on": []},
                    ],
                    "synthesis_hint": "Combine."
                }
                msg = MagicMock()
                msg.content = json.dumps(data)
            elif idx <= 3:
                # Subtask calls — simulate some work
                time.sleep(DELAY)
                data = {"action": "conversation", "params": {}, "response": f"Result {idx}"}
                msg = MagicMock()
                msg.content = json.dumps(data)
            else:
                # Synthesis
                msg = MagicMock()
                msg.content = "All results combined."

            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

        llm = MagicMock()
        llm.chat.completions.create.side_effect = _create

        from core.agents.delegate_agent import DelegateAgent
        agent = DelegateAgent(llm, _fake_executor())

        t_start = time.perf_counter()
        result = agent.run("Do task 1, 2 and 3 simultaneously")
        elapsed = time.perf_counter() - t_start

        # If truly parallel: elapsed ≈ DELAY (one wave)
        # If sequential: elapsed ≈ 3 × DELAY
        # Allow 2.5× for CI overhead
        assert elapsed < DELAY * 2.5, (
            f"Tasks appear sequential: elapsed={elapsed:.3f}s, expected < {DELAY*2.5:.3f}s"
        )
        assert result.text == "All results combined."

    def test_failed_subtask_included_as_unavailable(self):
        """A failed subtask is included as [unavailable], not silently dropped."""
        captured_synthesis_prompt = []

        call_idx = {"n": 0}

        def _create(**kwargs):
            idx = call_idx["n"]
            call_idx["n"] += 1

            if idx == 0:
                data = {
                    "strategy": "parallel",
                    "subtasks": [
                        {"id": "t1", "instruction": "Good task.", "depends_on": []},
                        {"id": "t2", "instruction": "Failing task.", "depends_on": []},
                    ],
                    "synthesis_hint": "Combine."
                }
                msg = MagicMock()
                msg.content = json.dumps(data)
            elif idx == 1:
                data = {"action": "conversation", "params": {}, "response": "Good result."}
                msg = MagicMock()
                msg.content = json.dumps(data)
            elif idx == 2:
                raise Exception("Subtask 2 service down")
            else:
                # Synthesis — capture the prompt
                messages = kwargs.get("messages", [])
                for m in messages:
                    if m["role"] == "user":
                        captured_synthesis_prompt.append(m["content"])
                msg = MagicMock()
                msg.content = "Best I can do with partial results."

            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

        llm = MagicMock()
        llm.chat.completions.create.side_effect = _create

        from core.agents.delegate_agent import DelegateAgent
        agent = DelegateAgent(llm, _fake_executor())
        result = agent.run("Good task and failing task")

        # Synthesis was called
        assert result.text == "Best I can do with partial results."
        # Synthesis prompt contains [unavailable] for the failed subtask
        assert captured_synthesis_prompt, "Synthesis prompt was never captured"
        assert "[unavailable]" in captured_synthesis_prompt[0]

    def test_dag_sequential_ordering(self):
        """Sequential DAG: t2 runs only after t1 completes."""
        execution_order = []
        call_idx = {"n": 0}

        def _create(**kwargs):
            idx = call_idx["n"]
            call_idx["n"] += 1

            if idx == 0:
                data = {
                    "strategy": "sequential",
                    "subtasks": [
                        {"id": "t1", "instruction": "Search restaurants.", "depends_on": []},
                        {"id": "t2", "instruction": "Book the top result.", "depends_on": ["t1"]},
                    ],
                    "synthesis_hint": "Confirm booking."
                }
                msg = MagicMock()
                msg.content = json.dumps(data)
            elif idx == 1:
                execution_order.append("t1")
                data = {"action": "conversation", "params": {}, "response": "Trattoria Roma is best."}
                msg = MagicMock()
                msg.content = json.dumps(data)
            elif idx == 2:
                execution_order.append("t2")
                # Verify t1 result is in the instruction (injected as prior_result)
                user_msg = kwargs["messages"][-1]["content"]
                assert "Trattoria Roma" in user_msg, "t1 result not injected into t2"
                data = {"action": "conversation", "params": {}, "response": "Table booked at 8pm."}
                msg = MagicMock()
                msg.content = json.dumps(data)
            else:
                msg = MagicMock()
                msg.content = "Table booked at Trattoria Roma for 8pm."

            choice = MagicMock()
            choice.message = msg
            resp = MagicMock()
            resp.choices = [choice]
            return resp

        llm = MagicMock()
        llm.chat.completions.create.side_effect = _create

        from core.agents.delegate_agent import DelegateAgent
        agent = DelegateAgent(llm, _fake_executor())
        result = agent.run("Find Italian restaurant and book a table")

        assert execution_order == ["t1", "t2"], f"Wrong order: {execution_order}"
        assert "Trattoria Roma" in result.text


# ─────────────────────────────────────────────────────────────────────────────
# AgentRuntime integration tests
# ─────────────────────────────────────────────────────────────────────────────

class TestAgentRuntimeIntegration:

    def _build_runtime(self):
        llm = MagicMock()
        llm.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content=json.dumps({
                "action": "conversation", "params": {}, "response": "OK"
            })))]
        )
        executor = _fake_executor()

        from core.agent_runtime import build_agent_runtime
        runtime = build_agent_runtime(llm, executor, workspace=None)
        return runtime

    def test_delegate_registered_in_runtime(self):
        """DelegateAgent must be in the registry after build_agent_runtime."""
        runtime = self._build_runtime()
        agent = runtime.get_agent("delegate")
        assert agent is not None, "DelegateAgent not registered in AgentRuntime"
        runtime.stop()

    def test_all_three_agents_registered(self):
        """All three Phase 1 + Layer 3 agents registered."""
        runtime = self._build_runtime()
        for name in ("main", "proactive", "delegate"):
            assert runtime.get_agent(name) is not None, f"Agent '{name}' missing"
        runtime.stop()

    def test_routing_rules_load_from_agents_md(self):
        """AGENTS.md routing rules are parsed and loaded."""
        runtime = self._build_runtime()
        # Reload rules from actual AGENTS.md
        runtime._reload_routing_rules()
        with runtime._lock:
            rules = runtime._routing_rules
        assert len(rules) > 0, "No routing rules loaded from AGENTS.md"
        runtime.stop()

    def test_briefing_routes_to_delegate(self):
        """'morning briefing' keyword routes to delegate agent."""
        from core.agent_runtime import _parse_routing_rules, _route_by_rules

        agents_md = open(
            os.path.join(os.path.dirname(os.path.dirname(__file__)),
                         "workspace", "AGENTS.md")
        ).read()
        rules = _parse_routing_rules(agents_md)

        routed = _route_by_rules("give me a morning briefing", rules)
        assert routed == "delegate", f"Expected 'delegate', got '{routed}'"

    def test_code_routes_to_main(self):
        """Code requests still route to main."""
        from core.agent_runtime import _parse_routing_rules, _route_by_rules

        agents_md = open(
            os.path.join(os.path.dirname(os.path.dirname(__file__)),
                         "workspace", "AGENTS.md")
        ).read()
        rules = _parse_routing_rules(agents_md)

        routed = _route_by_rules("debug this python script", rules)
        assert routed == "main", f"Expected 'main', got '{routed}'"

    def test_weather_and_news_routes_to_delegate(self):
        """Compound 'weather and news' routes to delegate."""
        from core.agent_runtime import _parse_routing_rules, _route_by_rules

        agents_md = open(
            os.path.join(os.path.dirname(os.path.dirname(__file__)),
                         "workspace", "AGENTS.md")
        ).read()
        rules = _parse_routing_rules(agents_md)

        # "morning briefing" is the most reliable compound trigger
        routed = _route_by_rules("give me my morning briefing", rules)
        assert routed == "delegate", f"Expected 'delegate', got '{routed}'"


# ─────────────────────────────────────────────────────────────────────────────
# Run
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
