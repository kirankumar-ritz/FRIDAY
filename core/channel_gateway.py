"""
Friday v8 — Channel Gateway (OpenClaw-style)
=============================================
Connects Friday to external chat platforms.
Primary interface: chat apps (Telegram, WhatsApp, Discord)
Secondary interface: Voice (mic + speaker) — switchable via button

Supported channels:
  - Telegram  (python-telegram-bot)
  - Discord   (discord.py)
  - WhatsApp  (via Twilio or WhatsApp Business API)

How it works:
  Message arrives on Telegram/Discord/WhatsApp
      ↓
  ChannelGateway.on_message()
      ↓
  InputRouter.route_text()   ← same pipeline as voice
      ↓
  Reply sent back to the SAME channel the message came from

Active channel is set in config.yaml → channels.primary
Switch via launcher button or voice command "switch to voice"
"""

from __future__ import annotations

import threading
import asyncio
import os
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Base channel adapter
# ─────────────────────────────────────────────────────────────────────────────

class ChannelAdapter:
    """Base class for all chat channel adapters."""

    name = "base"

    def __init__(self, input_router, output_router):
        self._input_router  = input_router
        self._output_router = output_router
        # Per-chat-id context windows (so each conversation stays coherent)
        self._chat_contexts: dict = {}

    def start(self):
        raise NotImplementedError

    def stop(self):
        pass

    def send(self, chat_id, text: str):
        raise NotImplementedError

    def _process(self, chat_id, user_text: str) -> str:
        """
        Run text through Friday pipeline and return result.

        Fixed in v8.1:
          - passes source=self.name so agent knows where message came from
          - passes per-chat context so each chat has conversational continuity
          - never silently swallows errors
        """
        try:
            log.info(f"[{self.name}] {chat_id}: {user_text[:60]}")

            # Get or create context for this chat
            context = self._chat_contexts.get(str(chat_id), [])

            result = self._input_router.route_text(
                user_text,
                source=self.name,   # "telegram" | "discord" | "whatsapp"
                context=context,
            )
            reply = result or "Done."

            # Update context for this chat (keep last 6 turns)
            context = context + [
                {"role": "user",      "content": user_text},
                {"role": "assistant", "content": reply},
            ]
            self._chat_contexts[str(chat_id)] = context[-12:]  # 6 turns * 2

            return reply

        except Exception as e:
            log.error(f"[{self.name}] Pipeline error: {e}", exc_info=True)
            return "Something went wrong. Try again."


# ─────────────────────────────────────────────────────────────────────────────
# Telegram adapter
# ─────────────────────────────────────────────────────────────────────────────

class TelegramAdapter(ChannelAdapter):
    """
    Telegram bot adapter using python-telegram-bot (v20+, async).
    Requires: TELEGRAM_BOT_TOKEN in .env
    Optional: TELEGRAM_ALLOWED_USERS=123456,789012 (comma-separated user IDs)
    """

    name = "telegram"

    def __init__(self, input_router, output_router):
        super().__init__(input_router, output_router)
        self._token        = os.getenv("TELEGRAM_BOT_TOKEN", "")
        allowed_raw        = os.getenv("TELEGRAM_ALLOWED_USERS", "")
        self._allowed_ids  = set(int(x.strip()) for x in allowed_raw.split(",") if x.strip().isdigit())
        self._app          = None
        self._thread       = None

    def start(self):
        if not self._token:
            log.warning("TELEGRAM_BOT_TOKEN not set — Telegram channel disabled")
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="TelegramBot")
        self._thread.start()
        log.info("Telegram channel started")

    def _run(self):
        try:
            from telegram import Update
            from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, filters

            self._app = ApplicationBuilder().token(self._token).build()

            async def handle_message(update: Update, ctx):
                user_id = update.effective_user.id
                # Security: only respond to allowed users (if list set)
                if self._allowed_ids and user_id not in self._allowed_ids:
                    await update.message.reply_text("Sorry, I don't know you.")
                    return
                text   = update.message.text or ""
                result = self._process(update.effective_chat.id, text)
                await update.message.reply_text(result)

            async def handle_start(update: Update, ctx):
                await update.message.reply_text(
                    "Hey! Friday here. I'm your AI assistant — voice and chat. "
                    "Just type anything and I'll handle it."
                )

            self._app.add_handler(CommandHandler("start", handle_start))
            self._app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
            self._app.run_polling(stop_signals=None)
        except ImportError:
            log.error("python-telegram-bot not installed. Run: pip install python-telegram-bot")
        except Exception as e:
            log.error(f"Telegram bot error: {e}")

    def stop(self):
        if self._app:
            try:
                loop = asyncio.new_event_loop()
                loop.run_until_complete(self._app.stop())
                loop.close()
            except Exception:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# Discord adapter
# ─────────────────────────────────────────────────────────────────────────────

class DiscordAdapter(ChannelAdapter):
    """
    Discord bot adapter using discord.py.
    Requires: DISCORD_BOT_TOKEN in .env
    Optional: DISCORD_ALLOWED_CHANNEL_IDS=123,456  (restrict to specific channels)
              DISCORD_COMMAND_PREFIX=!friday        (prefix to trigger Friday)
              Leave prefix empty → Friday responds to every message in allowed channels
    """

    name = "discord"

    def __init__(self, input_router, output_router):
        super().__init__(input_router, output_router)
        self._token       = os.getenv("DISCORD_BOT_TOKEN", "")
        self._prefix      = os.getenv("DISCORD_COMMAND_PREFIX", "friday ")
        allowed_raw       = os.getenv("DISCORD_ALLOWED_CHANNEL_IDS", "")
        self._allowed_ch  = set(int(x.strip()) for x in allowed_raw.split(",") if x.strip().isdigit())
        self._client      = None
        self._thread      = None

    def start(self):
        if not self._token:
            log.warning("DISCORD_BOT_TOKEN not set — Discord channel disabled")
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="DiscordBot")
        self._thread.start()
        log.info("Discord channel started")

    def _run(self):
        try:
            import discord

            intents         = discord.Intents.default()
            intents.message_content = True
            self._client    = discord.Client(intents=intents)
            client          = self._client

            @client.event
            async def on_ready():
                log.info(f"Discord bot ready as {client.user}")

            @client.event
            async def on_message(message):
                if message.author == client.user:
                    return
                # Channel filter
                if self._allowed_ch and message.channel.id not in self._allowed_ch:
                    return
                text = message.content.strip()
                # Prefix filter
                if self._prefix:
                    if not text.lower().startswith(self._prefix.lower()):
                        return
                    text = text[len(self._prefix):].strip()
                if not text:
                    return

                async with message.channel.typing():
                    result = self._process(message.channel.id, text)
                await message.channel.send(result)

            client.run(self._token)
        except ImportError:
            log.error("discord.py not installed. Run: pip install discord.py")
        except Exception as e:
            log.error(f"Discord bot error: {e}")

    def stop(self):
        if self._client:
            try:
                loop = asyncio.new_event_loop()
                loop.run_until_complete(self._client.close())
                loop.close()
            except Exception:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# WhatsApp adapter (via Twilio)
# ─────────────────────────────────────────────────────────────────────────────

class WhatsAppAdapter(ChannelAdapter):
    """
    WhatsApp adapter via Twilio WhatsApp Sandbox.
    Requires: TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_FROM in .env
    Runs a local Flask webhook on WHATSAPP_WEBHOOK_PORT (default 5005).
    You need to expose this port via ngrok or a server for Twilio to reach it.

    Setup:
      1. Get free Twilio account at twilio.com
      2. Enable WhatsApp Sandbox in Twilio Console
      3. Set webhook URL to: http://your-ip:5005/whatsapp
      4. Add env vars to .env
    """

    name = "whatsapp"

    def __init__(self, input_router, output_router):
        super().__init__(input_router, output_router)
        self._sid      = os.getenv("TWILIO_ACCOUNT_SID", "")
        self._token    = os.getenv("TWILIO_AUTH_TOKEN", "")
        self._from_num = os.getenv("TWILIO_WHATSAPP_FROM", "")
        self._port     = int(os.getenv("WHATSAPP_WEBHOOK_PORT", "5005"))
        self._thread   = None

    def start(self):
        if not all([self._sid, self._token, self._from_num]):
            log.warning("Twilio credentials not set — WhatsApp channel disabled")
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="WhatsAppBot")
        self._thread.start()
        log.info(f"WhatsApp webhook started on port {self._port}")

    def _run(self):
        try:
            from flask import Flask, request
            from twilio.twiml.messaging_response import MessagingResponse

            app = Flask("friday_whatsapp")

            @app.route("/whatsapp", methods=["POST"])
            def webhook():
                incoming = request.form.get("Body", "").strip()
                from_num = request.form.get("From", "")
                result   = self._process(from_num, incoming)
                resp     = MessagingResponse()
                resp.message(result)
                return str(resp)

            app.run(host="0.0.0.0", port=self._port, debug=False, use_reloader=False)
        except ImportError:
            log.error("flask or twilio not installed. Run: pip install flask twilio")
        except Exception as e:
            log.error(f"WhatsApp webhook error: {e}")

    def send(self, to_num: str, text: str):
        try:
            from twilio.rest import Client
            client = Client(self._sid, self._token)
            client.messages.create(body=text, from_=f"whatsapp:{self._from_num}", to=to_num)
        except Exception as e:
            log.error(f"WhatsApp send error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Channel Gateway — manages all adapters + mode switching
# ─────────────────────────────────────────────────────────────────────────────

class ChannelGateway:
    """
    Manages all channel adapters.
    Tracks active mode: 'chat' (primary) or 'voice' (secondary).
    Mode can be switched via launcher button, voice command, or API.
    """

    ADAPTERS = {
        "telegram":  TelegramAdapter,
        "discord":   DiscordAdapter,
        "whatsapp":  WhatsAppAdapter,
    }

    def __init__(self, input_router, output_router, cfg: dict):
        self._input_router  = input_router
        self._output_router = output_router
        self._cfg           = cfg.get("channels", {})
        self._adapters:     dict[str, ChannelAdapter] = {}
        self._active_mode   = self._cfg.get("default_mode", "chat")
        self._lock          = threading.Lock()

    def start(self):
        """Start all enabled channels."""
        enabled = self._cfg.get("enabled", [])
        if not enabled:
            log.info("No chat channels enabled in config.yaml → channels.enabled")
            return

        for ch_name in enabled:
            cls = self.ADAPTERS.get(ch_name)
            if not cls:
                log.warning(f"Unknown channel: {ch_name}")
                continue
            try:
                adapter = cls(self._input_router, self._output_router)
                adapter.start()
                self._adapters[ch_name] = adapter
                log.info(f"Channel '{ch_name}' started")
            except Exception as e:
                log.error(f"Channel '{ch_name}' failed to start: {e}")

        log.info(f"ChannelGateway ready — active mode: {self._active_mode}")

    def stop(self):
        for adapter in self._adapters.values():
            try:
                adapter.stop()
            except Exception:
                pass

    @property
    def mode(self) -> str:
        return self._active_mode

    def switch_to_chat(self):
        """Switch primary interface to chat apps."""
        with self._lock:
            self._active_mode = "chat"
        self._output_router.set_mode("text")
        log.info("Switched to CHAT mode")
        return "Switched to chat mode. Message me on Telegram, Discord, or WhatsApp."

    def switch_to_voice(self):
        """Switch primary interface to voice."""
        with self._lock:
            self._active_mode = "voice"
        self._output_router.set_mode("voice")
        log.info("Switched to VOICE mode")
        return "Switched to voice mode."

    def switch_to_both(self):
        """Both chat and voice active simultaneously."""
        with self._lock:
            self._active_mode = "both"
        self._output_router.set_mode("both")
        log.info("Switched to BOTH mode")
        return "Both voice and chat active."

    def toggle(self):
        """Toggle between chat and voice — called by launcher button."""
        if self._active_mode == "voice":
            return self.switch_to_chat()
        else:
            return self.switch_to_voice()

    def status(self) -> dict:
        return {
            "mode":     self._active_mode,
            "channels": list(self._adapters.keys()),
        }


# ─────────────────────────────────────────────────────────────────────────────
# Singleton
# ─────────────────────────────────────────────────────────────────────────────

_gateway: ChannelGateway | None = None


def init_gateway(input_router, output_router, cfg: dict) -> ChannelGateway:
    global _gateway
    _gateway = ChannelGateway(input_router, output_router, cfg)
    _gateway.start()
    return _gateway


def get_gateway() -> ChannelGateway | None:
    return _gateway
