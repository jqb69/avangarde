# utils/config_loader.py
import yaml
import os
from pathlib import Path

LABELED_PATH = os.getenv("LABELED_PATH", "/data/labeled.jsonl")
def load_config():
    # __file__ = /app/utils/config_loader.py → /app/config.yaml
    base_dir = Path(__file__).resolve().parent.parent
    config_path = base_dir / "config.yaml"

    if not config_path.exists():
        raise FileNotFoundError(f"❌ FATAL: config.yaml missing at {config_path}")

    with open(config_path, "r") as f:
        return yaml.safe_load(f)

# Load it once when the app starts
APP_CONFIG = load_config()
