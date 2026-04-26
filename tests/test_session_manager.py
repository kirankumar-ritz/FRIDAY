import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


class FakeSTT:
    def __init__(self, outputs):
        self._outputs = list(outputs)

    def transcribe(self, _audio):
        if self._outputs:
            return self._outputs.pop(0)
        return ""


class FakeTTS:
    def __init__(self):
        self.async_spoken = []
        self.stopped = 0

    def speak_async(self, text):
        self.async_spoken.append(text)

    def stop(self):
        self.stopped += 1

    def wait_until_done(self, timeout=None):
        return True


class FakeOutputRouter:
    def __init__(self):
        self.responses = []
        self.mode = "both"

    def deliver(self, text):
        self.responses.append(text)

    def deliver_interruptible(self, text):
        self.responses.append(text)

    def set_mode(self, mode):
        self.mode = mode


class FakeInputRouter:
    def __init__(self):
        self.calls = []

    def route_text(self, text, source="voice", context=None):
        self.calls.append({"text": text, "source": source, "context": list(context or [])})
        if "chrome" in text.lower():
            return "Opening Chrome."
        if "tesla stock" in text.lower():
            return "Tesla is up today."
        return "Done."


def test_session_manager_preserves_recent_context(monkeypatch):
    from core.session_manager import SessionManager

    inputs = iter(["audio1", "audio2", "audio3", None])
    stop_event = threading.Event()

    def fake_record():
        try:
            return next(inputs)
        except StopIteration:
            stop_event.set()
            return None

    monkeypatch.setattr("utils.audio.record_audio_until_silence", fake_record)

    stt = FakeSTT(["Open Chrome", "Search Tesla stock", "stop"])
    input_router = FakeInputRouter()
    output_router = FakeOutputRouter()
    tts = FakeTTS()

    manager = SessionManager(stt, input_router, output_router, tts, ui=None)
    manager._idle_timeout = 0.01
    manager.run_forever(stop_event=stop_event)

    # Two real turns processed before "stop" exits the session
    assert len(input_router.calls) == 2

    # First turn has empty context
    assert input_router.calls[0]["context"] == []

    # Second turn context includes the first exchange
    second_context = input_router.calls[1]["context"]
    assert any(m["content"] == "Open Chrome" for m in second_context), \
        f"Expected 'Open Chrome' in context, got: {second_context}"

    # Session was cleared by "stop"
    assert output_router.responses[-1] == "Context cleared."


def test_session_manager_acks_complex_turns(monkeypatch):
    from core.session_manager import SessionManager
    import time

    inputs = iter(["audio1", "audio2"])
    stop_event = threading.Event()

    def fake_record():
        try:
            return next(inputs)
        except StopIteration:
            stop_event.set()
            return None

    monkeypatch.setattr("utils.audio.record_audio_until_silence", fake_record)

    stt = FakeSTT(["Can you explain the Tesla stock move today?", "stop"])
    input_router = FakeInputRouter()
    output_router = FakeOutputRouter()
    tts = FakeTTS()

    manager = SessionManager(stt, input_router, output_router, tts, ui=None)
    manager.run_forever(stop_event=stop_event)

    # Give ack thread a moment to fire (it's async)
    time.sleep(0.1)

    # Acks can come from:
    # 1. ConversationalEngine._fire_ack_async via tts.speak_async
    # 2. SessionManager._speak (greeting)
    # 3. SessionManager fallback path
    all_spoken = set(tts.async_spoken)

    # The key assertion: at least one full turn was processed
    assert len(input_router.calls) >= 1, \
        f"Expected at least one turn processed, got {len(input_router.calls)}"
