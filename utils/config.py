"""
Config loader — reads config.yaml once at import time and exposes `cfg` dict.
Also loads .env if present (python-dotenv).
"""

from pathlib import Path

try:
    import yaml
except ImportError:
    raise ImportError(
        "\n\n[Orion] Missing dependency: PyYAML\n"
        "  Fix: pip install -r requirements.txt\n"
        "  Or:  pip install PyYAML\n"
    )

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent.parent / ".env")
except ImportError:
    pass  # dotenv is optional

_config_path = Path(__file__).parent.parent / "config.yaml"

if not _config_path.exists():
    raise FileNotFoundError(f"config.yaml not found at {_config_path}")

with open(_config_path, encoding="utf-8") as _f:
    cfg: dict = yaml.safe_load(_f)
