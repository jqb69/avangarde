# run/train_scorer.py
"""Thin API: embedding helper + high-level entry point.
Actual training lives in backtest.py and is called from main.py
the same way /test-dump was."""
import requests

def get_embedding(text: str, config: dict) -> list:
    """Reuse the same Ollama base_url already configured for chat."""
    ollama_cfg = config.get("llm", {}).get("ollama", {})
    base = str(ollama_cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
    url = f"{base}/api/embeddings"
    model = ollama_cfg.get("model", "qwen2.5:7b")
    try:
        r = requests.post(
            url,
            json={"model": model, "prompt": (text or "")[:2000]},
            timeout=10,
        )
        r.raise_for_status()
        return r.json().get("embedding", [])
    except Exception:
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