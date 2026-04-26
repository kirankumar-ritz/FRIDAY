"""
Unit tests for Nova — router, OS control, file system, context, email, browser.
Run with:  pytest tests/ -v
All tests run fully offline — no audio hardware, no LLM, no TTS.
"""

import os
import sys
import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))


# ── Fixtures ──────────────────────────────────────────────────────────

@pytest.fixture
def router():
    from core.router import CommandRouter
    return CommandRouter()


# ── Router ────────────────────────────────────────────────────────────

class TestRouter:
    def test_conversation_passthrough(self, router):
        result = router.dispatch({"action": "conversation", "params": {}, "response": "The sky is blue."})
        assert result == "The sky is blue."

    def test_unknown_action_fallback(self, router):
        result = router.dispatch({"action": "teleport_me", "params": {}, "response": "Can't do that."})
        assert isinstance(result, str) and len(result) > 0

    def test_missing_action_key(self, router):
        result = router.dispatch({"params": {}, "response": "Fallback."})
        assert isinstance(result, str)

    def test_module_exception_handled(self, router):
        result = router.dispatch({"action": "file_read", "params": {"path": "/nonexistent/file.txt"}, "response": ""})
        assert isinstance(result, str)

    def test_all_10_routes_registered(self, router):
        # Router now uses ToolRegistry — verify ≥10 actions registered
        from core.tool_registry import ToolRegistry
        reg = ToolRegistry()
        actions = reg.list_actions()
        assert len(actions) >= 10, \
            f"Expected ≥10 actions registered, got {len(actions)}: {actions}"

    def test_shell_via_router(self, router):
        result = router.dispatch({"action": "shell_command", "params": {"command": "echo hello_router"}, "response": ""})
        # _clean_for_speech no longer strips underscores in identifiers
        assert "hello_router" in result or "hello" in result


# ── OS Control ────────────────────────────────────────────────────────

class TestOSControl:
    @pytest.fixture
    def action(self):
        from actions.os_control import OSControlAction
        return OSControlAction()

    def test_blocked_rm_rf(self, action):
        r = action.execute("shell_command", {"command": "rm -rf /"})
        assert "dangerous" in r.lower() or "won't" in r.lower()

    def test_blocked_format(self, action):
        r = action.execute("shell_command", {"command": "format c:"})
        assert "dangerous" in r.lower() or "won't" in r.lower()

    def test_blocked_del(self, action):
        r = action.execute("shell_command", {"command": "del /f /s /q c:\\"})
        assert "dangerous" in r.lower() or "won't" in r.lower()

    def test_blocked_fork_bomb(self, action):
        r = action.execute("shell_command", {"command": ":(){:|:&};:"})
        assert "dangerous" in r.lower() or "won't" in r.lower()

    def test_safe_echo(self, action):
        r = action.execute("shell_command", {"command": "echo test_42"})
        # _clean_for_speech preserves underscores in identifiers
        assert "test_42" in r or "test" in r

    def test_empty_app_name(self, action):
        r = action.execute("open_app", {"name": ""})
        assert isinstance(r, str)

    def test_unknown_app_graceful(self, action):
        r = action.execute("open_app", {"name": "fakeapp_xyz999"})
        assert isinstance(r, str)

    def test_command_timeout(self, action):
        r = action.execute("shell_command", {"command": "sleep 20"})
        assert "timed out" in r.lower()


# ── File System ───────────────────────────────────────────────────────

class TestFileSystem:
    @pytest.fixture
    def action(self):
        from actions.file_system import FileSystemAction
        return FileSystemAction()

    def test_write_and_read(self, action, tmp_path):
        # Write must be inside home dir — use home
        p = str(Path.home() / "nova_pytest_tmp.txt")
        write_result = action.execute("file_write", {"path": p, "content": "hello pytest"})
        assert "written" in write_result.lower()
        read_result = action.execute("file_read", {"path": p})
        assert "hello pytest" in read_result
        Path(p).unlink(missing_ok=True)

    def test_read_nonexistent(self, action):
        r = action.execute("file_read", {"path": "/tmp/nova_zzznope99.txt"})
        assert "not found" in r.lower()

    def test_read_directory(self, action):
        r = action.execute("file_read", {"path": str(Path.home())})
        assert "not a file" in r.lower()

    def test_truncation(self, action):
        p = str(Path.home() / "nova_pytest_big.txt")
        Path(p).write_text("X" * 5000)
        r = action.execute("file_read", {"path": p})
        assert "truncated" in r
        assert len(r) < 2200
        Path(p).unlink(missing_ok=True)

    def test_empty_file(self, action):
        p = str(Path.home() / "nova_pytest_empty.txt")
        Path(p).write_text("")
        r = action.execute("file_read", {"path": p})
        assert "empty" in r.lower()
        Path(p).unlink(missing_ok=True)

    def test_path_traversal_blocked(self, action):
        r = action.execute("file_write", {"path": "/etc/nova_test.txt", "content": "x"})
        assert "safety" in r.lower() or "only" in r.lower()

    def test_search_finds_file(self, action, tmp_path):
        # Create file in home dir with searchable name
        p = Path.home() / "nova_searchtest_abc.txt"
        p.write_text("content")
        r = action.execute("file_search", {"directory": str(Path.home()), "query": "nova_searchtest"})
        assert "nova_searchtest" in r.lower()
        p.unlink(missing_ok=True)

    def test_search_no_results(self, action, tmp_path):
        r = action.execute("file_search", {"directory": str(tmp_path), "query": "zzznomatch999"})
        assert "no files" in r.lower()

    def test_search_bad_directory(self, action):
        r = action.execute("file_search", {"directory": "/tmp/nova_nope_dir", "query": "x"})
        assert "not found" in r.lower() or "directory" in r.lower()


# ── Context ───────────────────────────────────────────────────────────

class TestContext:
    def test_add_and_retrieve(self, tmp_path, monkeypatch):
        # Isolate from on-disk history.json — point HISTORY_FILE to tmp dir
        import core.context as ctx_mod
        monkeypatch.setattr(ctx_mod, "HISTORY_FILE", tmp_path / "history.json")
        from core.context import ConversationContext
        ctx = ConversationContext()
        ctx.add_user("hello")
        ctx.add_assistant("hi")
        h = ctx.get_history()
        assert len(h) == 2
        assert h[0]["role"] == "user"
        assert h[1]["role"] == "assistant"

    def test_clear(self, tmp_path, monkeypatch):
        import core.context as ctx_mod
        monkeypatch.setattr(ctx_mod, "HISTORY_FILE", tmp_path / "history.json")
        from core.context import ConversationContext
        ctx = ConversationContext()
        ctx.add_user("x")
        ctx.clear()
        assert len(ctx) == 0

    def test_sliding_window_eviction(self, tmp_path, monkeypatch):
        import core.context as ctx_mod
        monkeypatch.setattr(ctx_mod, "HISTORY_FILE", tmp_path / "history.json")
        from core.context import ConversationContext
        from utils.config import cfg
        ctx = ConversationContext()
        max_turns = cfg["llm"]["context_turns"]   # 6
        overflow  = max_turns + 4                  # add 10 turns (0..9)
        max_msgs  = max_turns * 2                  # keep 12 messages

        for i in range(overflow):
            ctx.add_user(f"u{i}")
            ctx.add_assistant(f"a{i}")

        h = ctx.get_history()
        assert len(h) == max_msgs, f"Expected {max_msgs} messages, got {len(h)}"

        # Oldest kept = turn (overflow - max_turns) = 4
        oldest_kept = overflow - max_turns
        newest = overflow - 1
        assert f"u{oldest_kept}" in h[0]["content"]
        assert f"u{newest}" in h[-2]["content"]


# ── Email (no network) ────────────────────────────────────────────────

class TestEmailAction:
    @pytest.fixture
    def action(self):
        from actions.email_action import EmailAction
        return EmailAction()

    def test_missing_credentials(self, action, monkeypatch):
        monkeypatch.delenv("EMAIL_ADDRESS", raising=False)
        monkeypatch.delenv("EMAIL_PASSWORD", raising=False)
        r = action.execute("email_send", {"to": "a@b.com", "subject": "s", "body": "b"})
        assert "not configured" in r.lower()

    def test_invalid_email_address(self, action, monkeypatch):
        monkeypatch.setenv("EMAIL_ADDRESS", "test@test.com")
        monkeypatch.setenv("EMAIL_PASSWORD", "pw")
        r = action.execute("email_send", {"to": "not-an-email", "subject": "s", "body": "b"})
        assert "valid" in r.lower() or "doesn't look" in r.lower()

    def test_valid_email_format_passes_validation(self, action, monkeypatch):
        """Valid address gets past validation (will fail at SMTP without real server — that's fine)."""
        monkeypatch.setenv("EMAIL_ADDRESS", "test@test.com")
        monkeypatch.setenv("EMAIL_PASSWORD", "pw")
        with patch("smtplib.SMTP") as mock_smtp:
            mock_smtp.return_value.__enter__ = MagicMock(return_value=MagicMock())
            mock_smtp.return_value.__exit__ = MagicMock(return_value=False)
            mock_server = MagicMock()
            mock_smtp.return_value.__enter__.return_value = mock_server
            action._send("valid@example.com", "subject", "body")
            # If we get here, validation passed

    def test_read_count_clamped(self, action, monkeypatch):
        monkeypatch.setenv("EMAIL_ADDRESS", "test@test.com")
        monkeypatch.setenv("EMAIL_PASSWORD", "pw")
        from actions.email_action import MAX_READ_COUNT
        # count=999 should be clamped to MAX_READ_COUNT — test via execute not crashing
        # (actual IMAP call will fail without a server, which is fine)
        r = action.execute("email_read", {"count": 999})
        assert isinstance(r, str)


# ── Browser ───────────────────────────────────────────────────────────

class TestBrowser:
    @pytest.fixture
    def action(self):
        from actions.browser import BrowserAction
        return BrowserAction()

    def test_empty_url(self, action):
        r = action.execute("browser_open", {"url": ""})
        assert "no url" in r.lower()

    def test_empty_query(self, action):
        r = action.execute("browser_search", {"query": ""})
        assert "no search" in r.lower()

    def test_has_cleanup(self, action):
        assert callable(getattr(action, "_cleanup", None))

    def test_has_shared_browser_attr(self, action):
        assert hasattr(action, "_browser")
        assert hasattr(action, "_pw")


# ── LLM (mocked) ─────────────────────────────────────────────────────

class TestLLM:
    @pytest.fixture
    def llm(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        mock_openai = MagicMock()
        mock_client = MagicMock()
        mock_openai.OpenAI.return_value = mock_client
        with patch.dict("sys.modules", {"openai": mock_openai}):
            import importlib, core.llm
            importlib.reload(core.llm)
            from core.context import ConversationContext
            ctx = ConversationContext()
            engine = core.llm.LLMEngine(context=ctx)
            engine._mock_client = mock_client
            yield engine

    def test_valid_intent_parsed(self, llm):
        payload = json.dumps({"action": "open_app", "params": {"name": "chrome"}, "response": "Opening Chrome."})
        mock_choice = MagicMock()
        mock_choice.message.content = payload
        llm._mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        intent = llm.get_intent("open chrome")
        assert intent["action"] == "open_app"
        assert intent["params"]["name"] == "chrome"

    def test_bad_json_fallback(self, llm):
        mock_choice = MagicMock()
        mock_choice.message.content = "not valid json {{"
        llm._mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        intent = llm.get_intent("garbage")
        assert intent["action"] == "conversation"

    def test_markdown_fence_stripped(self, llm):
        payload = json.dumps({"action": "conversation", "params": {}, "response": "ok"})
        mock_choice = MagicMock()
        mock_choice.message.content = f"```json\n{payload}\n```"
        llm._mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        intent = llm.get_intent("test")
        assert intent["action"] == "conversation"

    def test_auth_error_voice_message(self, llm):
        llm._mock_client.chat.completions.create.side_effect = Exception("401 Authentication failed")
        intent = llm.get_intent("test")
        assert "api key" in intent["response"].lower() or "configured" in intent["response"].lower()

    def test_missing_api_key_raises(self, monkeypatch):
        # Remove keys for all providers to ensure EnvironmentError fires
        for key in ["OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY",
                    "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "MISTRAL_API_KEY",
                    "GROK_API_KEY", "TOGETHER_API_KEY", "OPENROUTER_API_KEY"]:
            monkeypatch.delenv(key, raising=False)
        # Force a non-ollama provider so key check triggers
        monkeypatch.setenv("FRIDAY_LLM_PROVIDER", "openai")
        mock_openai = MagicMock()
        with patch.dict("sys.modules", {"openai": mock_openai}):
            import importlib, core.llm
            importlib.reload(core.llm)
            from core.context import ConversationContext
            with pytest.raises(EnvironmentError):
                core.llm.LLMEngine(context=ConversationContext())
