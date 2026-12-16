# run/train_scorer.py
"""Thin API: embedding helper + high-level entry point.
Actual training lives in backtest.py and is called from main.py
the same way /test-dump was."""
import requests

def get_embedding(text: str, config: dict) -> list:
    # Prefer the same env var Mikie uses
    base = (
        os.getenv("OLLAMA_BASE_URL")
        or config.get("llm", {}).get("ollama", {}).get("base_url")
        or "http://127.0.0.1:11434"
    ).rstrip("/")
    # strip /v1 if present — embeddings live at /api/embeddings
    if base.endswith("/v1"):
        base = base[:-3]
    url = f"{base}/api/embeddings"
    model = (
        os.getenv("OLLAMA_MODEL")
        or config.get("llm", {}).get("ollama", {}).get("model")
        or "qwen2.5:7b"
    )
    try:
        r = requests.post(
            url,
            json={"model": model, "prompt": (text or "")[:2000]},
            timeout=15,
        )
        r.raise_for_status()
        return r.json().get("embedding") or []
    except Exception as e:
        print(f"[embed] failed: {e} | url={url}")
        return []

def prepare_xy(labeled, config):
    """Turn labeled rows into (X, y) using get_embedding. Called by backtest."""
    X, y = [], []
    for row in labeled:
        emb = get_embedding(row.get("text", ""), config)
        if not emb:
            continue
        y.append(1 if row.get("label") == "BUY" else 0)
        X.append(emb)
    return X, y
