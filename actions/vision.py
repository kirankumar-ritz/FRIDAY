"""
Vision Action — takes a screenshot and describes what's on screen using
Gemini Flash 2.5 vision API. Falls back to OCR if no API key.
"""

from __future__ import annotations
import os
import base64
import json
import urllib.request
import urllib.error
import tempfile
from pathlib import Path
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

GEMINI_VISION_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash-preview-05-20:generateContent"
)

VISION_PROMPT = (
    "You are describing a computer screen to a voice assistant. "
    "Describe what is currently on the screen in 2-3 natural spoken sentences. "
    "Focus on what the user is actively doing — the main app, any open documents, "
    "visible text, or key UI elements. Be specific and useful, not generic. "
    "No markdown, no lists — pure spoken English only."
)


class VisionAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "vision_describe":
            return self._describe_screen(params.get("focus", ""))
        return ""

    def _describe_screen(self, focus: str = "") -> str:
        try:
            import PIL.ImageGrab as ImageGrab
        except ImportError:
            return "Vision needs Pillow. Run: pip install Pillow"

        try:
            img = ImageGrab.grab()
            # Resize to 1280px wide to save API tokens while keeping clarity
            w, h = img.size
            if w > 1280:
                ratio = 1280 / w
                img = img.resize((1280, int(h * ratio)))

            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
                tmp_path = f.name
            img.save(tmp_path, "JPEG", quality=85)

            with open(tmp_path, "rb") as f:
                img_b64 = base64.b64encode(f.read()).decode()
            os.unlink(tmp_path)

        except Exception as e:
            log.error(f"Screenshot for vision failed: {e}")
            return "Couldn't capture the screen."

        api_key = os.getenv("GEMINI_API_KEY", "")
        if not api_key or api_key.startswith("paste-"):
            log.warning("GEMINI_API_KEY not set — falling back to OCR")
            return self._ocr_fallback()

        prompt = VISION_PROMPT
        if focus:
            prompt += f" The user specifically wants to know about: {focus}"

        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": img_b64}},
                ]
            }],
            "generationConfig": {
                "temperature": 0.3,
                "maxOutputTokens": 256,
            }
        }

        try:
            url  = f"{GEMINI_VISION_URL}?key={api_key}"
            data = json.dumps(payload).encode()
            req  = urllib.request.Request(
                url, data=data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode())

            text = (
                result.get("candidates", [{}])[0]
                      .get("content", {})
                      .get("parts", [{}])[0]
                      .get("text", "")
                      .strip()
            )
            if text:
                log.info(f"Vision result: {text[:80]}")
                return text
            return "I looked at the screen but couldn't make sense of it."

        except urllib.error.HTTPError as e:
            body = e.read().decode()
            log.error(f"Gemini vision HTTP error {e.code}: {body[:200]}")
            if e.code == 400:
                return "Vision request was invalid — check your Gemini API key."
            if e.code == 429:
                return "Gemini vision quota hit — try again in a moment."
            return "Vision API error. Check your GEMINI_API_KEY in .env"
        except Exception as e:
            log.error(f"Vision API failed: {e}")
            return self._ocr_fallback()

    def _ocr_fallback(self) -> str:
        try:
            import PIL.ImageGrab as ImageGrab
            import pytesseract
            img  = ImageGrab.grab()
            text = pytesseract.image_to_string(img)
            text = " ".join(text.split())[:250]
            return f"Screen text (OCR): {text}" if text.strip() else "Nothing readable on screen."
        except Exception:
            return "No GEMINI_API_KEY set. Add it to .env to enable screen vision."
