"""
Weather Action — rich weather via OpenWeatherMap API.
Falls back to web_search if no key set.

Add to .env:
  OPENWEATHER_API_KEY=your_key_here
  WEATHER_CITY=Bengaluru    (optional default city)

Get free key at: openweathermap.org/api → sign up → API keys
Free tier: 60 calls/min, current weather + 5-day forecast.
"""

from __future__ import annotations
import os
import json
import urllib.request
import urllib.parse
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

BASE_URL = "https://api.openweathermap.org/data/2.5"


class WeatherAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        city = params.get("city", "") or os.getenv("WEATHER_CITY", "")
        if action == "weather_current":
            return self._current(city)
        elif action == "weather_forecast":
            return self._forecast(city)
        return ""

    def _api_key(self) -> str:
        key = os.getenv("OPENWEATHER_API_KEY", "")
        if not key or key.startswith("paste-"):
            return ""
        return key

    def _current(self, city: str) -> str:
        key = self._api_key()
        if not key:
            return self._fallback(city, "current weather")

        if not city:
            return "Which city's weather do you want?"

        try:
            url  = f"{BASE_URL}/weather?q={urllib.parse.quote(city)}&appid={key}&units=metric"
            with urllib.request.urlopen(url, timeout=6) as r:
                data = json.loads(r.read())

            temp    = round(data["main"]["temp"])
            feels   = round(data["main"]["feels_like"])
            desc    = data["weather"][0]["description"]
            humidity= data["main"]["humidity"]
            name    = data.get("name", city)
            wind    = round(data["wind"]["speed"] * 3.6)  # m/s to km/h

            return (
                f"In {name} it's {temp}°C, feels like {feels}°C, {desc}. "
                f"Humidity {humidity}%, wind {wind} km/h."
            )
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return f"Couldn't find weather for {city}."
            log.error(f"Weather API error {e.code}")
            return self._fallback(city, "current weather")
        except Exception as e:
            log.error(f"Weather error: {e}")
            return self._fallback(city, "current weather")

    def _forecast(self, city: str) -> str:
        key = self._api_key()
        if not key:
            return self._fallback(city, "weather forecast")

        if not city:
            return "Which city's forecast do you want?"

        try:
            url = f"{BASE_URL}/forecast?q={urllib.parse.quote(city)}&appid={key}&units=metric&cnt=8"
            with urllib.request.urlopen(url, timeout=6) as r:
                data = json.loads(r.read())

            name  = data["city"]["name"]
            items = data["list"][:4]  # next 12 hours (3h intervals)
            parts = []
            for item in items:
                time = item["dt_txt"].split(" ")[1][:5]
                t    = round(item["main"]["temp"])
                desc = item["weather"][0]["description"]
                parts.append(f"{time}: {t}°C, {desc}")

            return f"Forecast for {name} — " + " | ".join(parts) + "."
        except Exception as e:
            log.error(f"Forecast error: {e}")
            return self._fallback(city, "weather forecast")

    def _fallback(self, city: str, what: str) -> str:
        """If no API key, route to web search."""
        try:
            from actions.web_search import WebSearchAction
            query = f"{what} {city}" if city else what
            return WebSearchAction().execute("web_search", {"query": query})
        except Exception:
            return f"Add OPENWEATHER_API_KEY to .env for rich weather. Get free key at openweathermap.org"
