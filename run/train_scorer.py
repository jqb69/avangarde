# run/train_scorer.py
"""Thin API: embedding helper + high-level entry point.
Actual training lives in backtest.py and is called from main.py
the same way /test-dump was."""
import requests
import os


def get_embedding(text: str, config: dict) -> list:
    key = os.getenv("NEMOTRON_KEY")
    if key:
        try:
            r = requests.post(
                "https://openrouter.ai/api/v1/embeddings",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": "nvidia/nemotron-3.5-embed-8b:free",
                    "input": (text or "")[:2000],
                },
                timeout=20,
            )
            r.raise_for_status()
            data = r.json().get("data") or []
            if data and data[0].get("embedding"):
                return data[0]["embedding"]
        except Exception as e:
            body = getattr(e, "response", None)
            body_text = body.text[:300] if body is not None else ""
            print(f"[nemotron-embed] failed: {e} | body={body_text}")

    return get_ollama_embedding(text, config)


def get_ollama_embedding(text: str, config: dict) -> list:
    base = (
        os.getenv("OLLAMA_BASE_URL")
        or config.get("llm", {}).get("ollama", {}).get("base_url")
        or "http://127.0.0.1:11434"
    ).rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    url = f"{base}/api/embeddings"
    model = (
        os.getenv("OLLAMA_EMBED_MODEL")
        or config.get("llm", {}).get("ollama", {}).get("embed_model")
        or "nomic-embed-text"
    )
    try:
        r = requests.post(
            url,
            json={"model": model, "prompt": (text or "")[:2000]},
            timeout=15,
        )
        r.raise_for_status()
        emb = r.json().get("embedding") or []
        if not emb:
            print(f"[embed] empty vector from {model}")
        return emb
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
