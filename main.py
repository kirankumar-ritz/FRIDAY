"""
FRIDAY v8.0 — OpenClaw-Upgraded Architecture

Pipeline (fast path):
  Wake/Text → InputRouter → IntentClassifier → FAST (rule match) → Executor → OutputRouter → TTS/Chat

Pipeline (smart path):
  Wake/Text → InputRouter → IntentClassifier → MISS → LLM (+memory +skills) → Executor → OutputRouter → TTS/Chat

New in v8:
  ┌─────────────────────────────────────────────────────────────────┐
  │ Upgrade 1 — Dual Interface (Voice + Text Chat)                 │
  │   chat_interface.py  →  InputRouter  →  existing pipeline      │
  │   OutputRouter dispatches to TTS and/or chat window            │
  │   Ctrl+Shift+F toggles focus between text and voice            │
  ├─────────────────────────────────────────────────────────────────┤
  │ Upgrade 2 — Expanded LLM Support                               │
  │   DeepSeek v3/R1, GPT-4o, Mistral added to config.yaml        │
  │   Launcher dropdown → writes config.yaml → engine hot-reloads  │
  ├─────────────────────────────────────────────────────────────────┤
  │ Upgrade 3 — Persistent 24/7 Memory (SQLite)                   │
  │   memory_db.py: unlimited entries, timestamp+topic+source      │
  │   Semantic keyword search before every LLM call                │
  │   Auto-extract facts from every user message                   │
  │   Nightly summariser at 03:00 AM                               │
  ├─────────────────────────────────────────────────────────────────┤
  │ OpenClaw Extras                                                 │
  │   skills_engine.py: SKILL.md hot-reload, self-write            │
  │   cron_scheduler.py: background agents, heartbeat daemon       │
  └─────────────────────────────────────────────────────────────────┘

What stays exactly as-is:
  Wake word engine, STT/Whisper pipeline, all 16 action modules,
  MCP server, ElevenLabs/pyttsx3 TTS, web dashboard, fast-path router
"""

import sys
import os
import time
import signal
import threading
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env")

from utils.logger import get_logger
log = get_logger(__name__)

_stop_event = threading.Event()
_startup_error = None


def _get_cfg_value(*keys, default=None):
    try:
        from utils.config import cfg
        val = cfg
        for k in keys:
            val = val[k]
        return val
    except (KeyError, TypeError):
        return default


def _validate_environment():
    errors = []
    provider = _get_cfg_value("llm", "provider", default="groq")
    KEY_MAP = {
        "gemini":     ("GEMINI_API_KEY",     "aistudio.google.com/apikey"),
        "claude":     ("ANTHROPIC_API_KEY",  "console.anthropic.com"),
        "openai":     ("OPENAI_API_KEY",     "platform.openai.com/api-keys"),
        "groq":       ("GROQ_API_KEY",       "console.groq.com"),
        "grok":       ("GROK_API_KEY",       "console.x.ai"),
        "together":   ("TOGETHER_API_KEY",   "api.together.xyz"),
        "openrouter": ("OPENROUTER_API_KEY", "openrouter.ai/keys"),
        "deepseek":   ("DEEPSEEK_API_KEY",   "platform.deepseek.com"),
        "mistral":    ("MISTRAL_API_KEY",    "console.mistral.ai"),
        "ollama":     (None, None),
    }
    key_env, key_url = KEY_MAP.get(provider, (None, None))
    if key_env and not os.getenv(key_env):
        errors.append(f"{key_env} not set  →  {key_url}")

    tts_prov = _get_cfg_value("tts", "provider", default="elevenlabs")
    if tts_prov == "elevenlabs" and not os.getenv("ELEVENLABS_API_KEY"):
        errors.append("ELEVENLABS_API_KEY not set — switch tts.provider to pyttsx3 in config.yaml")

    if errors:
        details = "; ".join(errors)
        log.error("FRIDAY cannot start — missing configuration:")
        for e in errors:
            log.error(f"  - {e}")
        raise RuntimeError(f"Missing configuration: {details}")


def build_pipeline():
    from core.stt import SpeechToText
    from core.llm import LLMEngine
    from core.tts import TextToSpeech
    from core.router import CommandRouter
    from core.executor import ExecutionEngine
    from core.context import ConversationContext
    from core.io_router import InputRouter, OutputRouter
    from workflows.engine import WorkflowEngine

    log.info("Initialising FRIDAY v8.0...")

    wake = None
    if _get_cfg_value("wake_word", "enabled", default=True):
        try:
            from core.wake_word import WakeWordEngine

            wake = WakeWordEngine()
        except (EnvironmentError, RuntimeError, ImportError) as e:
            log.error(f"Wake word engine failed: {e}")
            raise RuntimeError(f"Wake word engine failed: {e}") from e
    else:
        log.info("Wake word disabled - engine will run in always-on conversational mode.")

    try:
        stt = SpeechToText()
    except Exception as e:
        log.error(f"STT failed: {e}")
        raise RuntimeError(f"STT failed: {e}") from e

    try:
        tts = TextToSpeech()
    except Exception as e:
        log.error(f"TTS failed: {e}")
        raise RuntimeError(f"TTS failed: {e}") from e

    ctx      = ConversationContext()
    llm      = LLMEngine(context=ctx)
    router   = CommandRouter()
    executor = ExecutionEngine(router)
    workflow = WorkflowEngine(executor)

    # v8: InputRouter + OutputRouter (Upgrade 1)
    interface_mode = _get_cfg_value("interface", "default", default="voice")
    input_router   = InputRouter(llm, executor, workflow)
    output_router  = OutputRouter(tts, mode=interface_mode)

    log.info("FRIDAY v8.0 ready.")
    # Return llm.client for AgentRuntime (Layer 2)
    return wake, stt, llm, router, executor, workflow, tts, input_router, output_router


def _ui_post(ui, event: str, data: str = ""):
    if ui is None:
        return
    try:
        ui.post(event, data)
    except Exception:
        pass
    try:
        from dashboard import post_event
        post_event(event, data)
    except Exception:
        pass


def engine_loop(ui=None):
    _validate_environment()
    wake, stt, llm, router, executor, workflow, tts, input_router, output_router = build_pipeline()
    from core.session_manager import SessionManager

    session_manager = SessionManager(
        stt=stt,
        input_router=input_router,
        output_router=output_router,
        tts=tts,
        ui=ui,
    )
    if wake is not None:
        wake.set_session_manager(session_manager)

    # ── Layer 1: Workspace (SOUL.md, AGENTS.md, HEARTBEAT.md, USER.md) ───────
    try:
        from core.workspace import get_workspace
        workspace = get_workspace()
        log.info("Workspace loaded — SOUL.md / HEARTBEAT.md / USER.md active")
    except Exception as e:
        log.warning(f"Workspace unavailable: {e}")
        workspace = None

    # ── Layer 1: Expose input_router globally (for heartbeat task runner) ─────
    try:
        import core as _core
        _core._global_input_router = input_router
    except Exception:
        pass

    # ── Layer 2: Agent Runtime (Main + Proactive agents) ─────────────────────
    agent_runtime = None
    try:
        from core.agent_runtime import build_agent_runtime
        agent_runtime = build_agent_runtime(
            llm_client = llm.client,
            executor   = executor,
            workspace  = workspace,
        )
        # Wire runtime into InputRouter
        input_router.set_agent_runtime(agent_runtime)
        # Expose for heartbeat task runner
        _core._global_input_router = input_router
        log.info("Layer 2: AgentRuntime online — Main + Proactive agents")
    except Exception as e:
        log.warning(f"AgentRuntime unavailable: {e} — falling back to direct LLM")

    # ── ConversationalEngine — wire into SessionManager, OutputRouter ─────────
    # Build it once here so voice + text share a SINGLE engine instance
    # (same context, same engagement state, same proactivity cooldowns)
    conv_engine = None
    try:
        from core.conversational_engine import build_conversational_engine
        conv_engine = build_conversational_engine(
            input_router  = input_router,
            output_router = output_router,
            tts           = tts,
        )
        # Inject into SessionManager so voice turns use it
        session_manager._conv_engine = conv_engine
        log.info("ConversationalEngine: wired into SessionManager (voice path)")

        # Wire into OutputRouter for text-mode reply formatting
        output_router.set_conversational_engine(conv_engine)
        log.info("ConversationalEngine: wired into OutputRouter (text path)")
    except Exception as e:
        log.warning(f"ConversationalEngine unavailable: {e} — sessions use fallback")

    # ── ChatInterface — build + wire ConversationalEngine ────────────────────
    # Only built when interface mode includes text
    interface_mode = _get_cfg_value("interface", "default", default="voice")
    chat_iface = None
    if interface_mode in ("text", "both"):
        try:
            # ChatInterface needs a tk root — only available if UI is loaded
            # Deferred: ui module builds the window; we just wire the engine
            if ui and hasattr(ui, "set_chat_engine"):
                ui.set_chat_engine(conv_engine)
                log.info("ConversationalEngine: wired into ChatInterface (text path)")
        except Exception as e:
            log.warning(f"ChatInterface engine wiring failed: {e}")

    # ── v8: Persistent memory — start nightly summariser ────────────────────
    try:
        from core.memory_db import start_summariser
        start_summariser()
        log.info("Persistent memory (SQLite) online")
    except Exception as e:
        log.warning(f"Memory summariser unavailable: {e}")

    # ── v8: Skills engine ────────────────────────────────────────────────────
    try:
        from core.skills_engine import get_skills_engine
        skills = get_skills_engine()
        log.info(f"Skills engine: {len(skills.list_names())} skills loaded")
    except Exception as e:
        log.warning(f"Skills engine unavailable: {e}")

    # ── v8: Cron scheduler + HEARTBEAT.md hot-sync ──────────────────────────
    try:
        from core.cron_scheduler import init_cron, get_scheduler
        from utils.config import cfg
        sched = init_cron(tts, executor, cfg)
        # Wire HEARTBEAT.md changes → cron hot-sync
        if workspace:
            workspace.on_heartbeat_change(sched.sync_from_heartbeat)
            log.info("HEARTBEAT.md hot-sync wired into cron scheduler")
        # Wire proactive agent into cron for heartbeat_task jobs (Layer 2)
        if agent_runtime:
            proactive = agent_runtime.get_agent("proactive")
            if proactive:
                sched._proactive_agent = proactive
                log.info("Proactive agent wired into cron scheduler")
        log.info("Cron scheduler + proactive agent online")
    except Exception as e:
        log.warning(f"Cron scheduler unavailable: {e}")
        try:
            from actions.proactive import init_proactive
            from utils.config import cfg
            init_proactive(tts, cfg)
        except Exception:
            pass

    # ── v8: Channel Gateway (Telegram / Discord / WhatsApp) ─────────────────
    try:
        from core.channel_gateway import init_gateway
        from utils.config import cfg
        gateway = init_gateway(input_router, output_router, cfg)
        # Apply default mode from config
        default_mode = cfg.get("channels", {}).get("default_mode", "chat")
        if default_mode == "voice":
            gateway.switch_to_voice()
        elif default_mode == "both":
            gateway.switch_to_both()
        else:
            gateway.switch_to_chat()
        log.info(f"Channel gateway online — mode: {gateway.mode}")
    except Exception as e:
        log.warning(f"Channel gateway unavailable: {e}")

    # ── Alerts ───────────────────────────────────────────────────────────────
    try:
        from actions.alerts import init_alerts
        init_alerts(tts, ui)
    except Exception as e:
        log.warning(f"Alert system unavailable: {e}")

    # ── Web dashboard ────────────────────────────────────────────────────────
    try:
        from utils.config import cfg
        dash_cfg = cfg.get("dashboard", {})
        if dash_cfg.get("enabled", True):
            from dashboard import start_dashboard_thread
            start_dashboard_thread(
                host=dash_cfg.get("host", "127.0.0.1"),
                port=dash_cfg.get("port", 8080),
            )
    except Exception as e:
        log.warning(f"Dashboard unavailable: {e}")

    _ui_post(ui, "state", "idle")
    # Deliver startup greeting via TTS only — chat window may not be wired yet.
    # We use _speak on the tts object directly to avoid the "No chat window"
    # warning that fires when mode == "both" but the window isn't ready.
    try:
        tts.speak_async("Friday online. Always-on conversation mode engaged.")
    except Exception:
        pass

    if wake is None:
        log.info("Entering always-on conversational loop.")
        session_manager.run_forever(stop_event=_stop_event)
        # run_forever only returns when _stop_event is set — we're done
        log.info("Engine shutting down (always-on loop exited).")
        return

    # Wake word loop
    while not _stop_event.is_set():
        try:
            _ui_post(ui, "state", "idle")
            if wake and wake.wait_for_wake_word():
                wake.on_wake()
                wake.resume()
        except Exception as e:
            log.error(f"Main loop error: {e}", exc_info=True)
            _ui_post(ui, "state", "idle")
            try:
                output_router.deliver("Something went wrong. Still listening.")
            except Exception:
                pass

    log.info("Engine shutting down...")
    try:
        wake.stop()
    except Exception:
        pass


def main():
    global _startup_error

    def shutdown(sig=None, frame=None):
        log.info("Shutting down...")
        _stop_event.set()
        sys.exit(0)

    def engine_runner():
        global _startup_error
        try:
            engine_loop(ui)
        except BaseException as e:
            _startup_error = e
            _stop_event.set()
            log.error(f"Engine thread terminated: {e}", exc_info=True)
            _ui_post(ui, "state", "idle")
            _ui_post(ui, "response", f"Startup failed: {e}")

    signal.signal(signal.SIGINT,  shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    ui = None
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "friday_ui", Path(__file__).parent / "ui.py"
        )
        friday_ui = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(friday_ui)
        ui = friday_ui
    except Exception as e:
        log.warning(f"UI unavailable: {e}")

    try:
        from tray import launch_tray
        launch_tray(stop_callback=shutdown)
    except Exception:
        pass

    engine_thread = threading.Thread(
        target=engine_runner,
        daemon=True, name="FridayEngine"
    )
    engine_thread.start()

    if ui:
        try:
            app = ui.FridayHUD()
            def _watch_engine():
                if _startup_error is not None or (not engine_thread.is_alive() and not _stop_event.is_set()):
                    log.error("Engine is no longer running; closing UI.")
                    try:
                        app.destroy()
                    except Exception:
                        pass
                    shutdown()
                    return
                app.after(500, _watch_engine)

            app.after(500, _watch_engine)
            app.mainloop()
        except Exception as e:
            log.warning(f"UI error: {e}")
            while engine_thread.is_alive():
                engine_thread.join(timeout=1.0)
    else:
        while engine_thread.is_alive():
            engine_thread.join(timeout=1.0)
        if _startup_error is not None:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
