"""
Spotify Action — full playback control via Spotify Web API + spotipy.
Handles: play, pause, next, previous, volume, search and play by name,
get currently playing track.

Requires in .env:
  SPOTIFY_CLIENT_ID=...
  SPOTIFY_CLIENT_SECRET=...
  SPOTIFY_REDIRECT_URI=http://localhost:8888/callback
"""

from __future__ import annotations
import os
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

SCOPE = (
    "user-read-playback-state "
    "user-modify-playback-state "
    "user-read-currently-playing "
    "streaming"
)


class SpotifyAction(ActionModule):
    def __init__(self):
        self._sp = None

    def _client(self):
        if self._sp:
            return self._sp
        try:
            import spotipy
            from spotipy.oauth2 import SpotifyOAuth
        except ImportError:
            raise ImportError("pip install spotipy")

        client_id     = os.getenv("SPOTIFY_CLIENT_ID", "")
        client_secret = os.getenv("SPOTIFY_CLIENT_SECRET", "")
        redirect_uri  = os.getenv("SPOTIFY_REDIRECT_URI", "http://localhost:8888/callback")

        if not client_id or client_id.startswith("paste-"):
            raise EnvironmentError(
                "SPOTIFY_CLIENT_ID not set. "
                "Get it at developer.spotify.com/dashboard → create app → Settings"
            )

        cache_path = os.path.join(os.path.dirname(__file__), "..", ".spotify_cache")
        auth = SpotifyOAuth(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scope=SCOPE,
            cache_path=cache_path,
            open_browser=True,
        )
        self._sp = spotipy.Spotify(auth_manager=auth)
        log.info("Spotify client ready.")
        return self._sp

    def execute(self, action: str, params: dict) -> str:
        try:
            sp = self._client()
        except ImportError:
            return "Spotify needs spotipy. Run: pip install spotipy"
        except EnvironmentError as e:
            return str(e)
        except Exception as e:
            return f"Spotify auth failed: {e}"

        try:
            if action == "spotify_play":
                return self._play(sp, params.get("query", ""))
            elif action == "spotify_pause":
                sp.pause_playback()
                return "Paused."
            elif action == "spotify_resume":
                sp.start_playback()
                return "Playing."
            elif action == "spotify_next":
                sp.next_track()
                return "Next track."
            elif action == "spotify_previous":
                sp.previous_track()
                return "Previous track."
            elif action == "spotify_volume":
                vol = max(0, min(100, int(params.get("level", 50))))
                sp.volume(vol)
                return f"Spotify volume set to {vol}%."
            elif action == "spotify_current":
                return self._current(sp)
        except Exception as e:
            err = str(e).lower()
            if "no active device" in err:
                return "Open Spotify on your phone or desktop first, then try again."
            log.error(f"Spotify action {action} failed: {e}")
            return f"Spotify error: {e}"
        return ""

    def _play(self, sp, query: str) -> str:
        if not query:
            try:
                sp.start_playback()
                return "Playing."
            except Exception:
                return "Open Spotify first, then say what to play."

        results = sp.search(q=query, type="track,artist,playlist", limit=1)
        track = (results.get("tracks", {}).get("items") or [None])[0]
        if track:
            sp.start_playback(uris=[track["uri"]])
            artist = track["artists"][0]["name"] if track.get("artists") else ""
            name   = track["name"]
            return f"Playing {name} by {artist}." if artist else f"Playing {name}."

        # Try playlist
        plist = (results.get("playlists", {}).get("items") or [None])[0]
        if plist:
            sp.start_playback(context_uri=plist["uri"])
            return f"Playing playlist {plist['name']}."

        return f"Couldn't find {query} on Spotify."

    def _current(self, sp) -> str:
        current = sp.current_playback()
        if not current or not current.get("item"):
            return "Nothing playing on Spotify right now."
        item   = current["item"]
        name   = item.get("name", "unknown")
        artist = item["artists"][0]["name"] if item.get("artists") else ""
        state  = "playing" if current.get("is_playing") else "paused"
        return f"{name} by {artist} is {state}." if artist else f"{name} is {state}."
