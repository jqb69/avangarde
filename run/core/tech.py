from core.tech import tech_score

def decide_from_event(self, event, price: float, ohlc=None) -> Dict[str, Any]:
    text = event.get("text") if isinstance(event, dict) else str(event)

    if not self.filter.is_relevant(text):
        return {"side": "hold", "lots": 0.0}

    # LLM signal
    raw_res = self.brain.get_decision(text, context=None, is_emergency=False)
    res = extract_json(raw_res)
    llm_side = "hold"
    llm_conf = 0.0
    if res and res.get("decision") not in (None, "HOLD"):
        llm_side = "buy" if res["decision"] == "BUY" else "sell" if res["decision"] == "SELL" else "hold"
        llm_conf = float(res.get("confidence", 0.5))

    # Technical overlay (optional)
    tech = {}
    if ohlc is not None and not ohlc.empty:
        tech = tech_score(ohlc, price)

    # Simple fusion (tune weights later)
    score = 0.0
    if llm_side == "buy":
        score += llm_conf * 0.6
    elif llm_side == "sell":
        score -= llm_conf * 0.6

    if tech:
        score += tech.get("rsi_score", 0) * 0.2
        score += np.sign(tech.get("alpha", 0)) * min(abs(tech.get("alpha", 0)) / 5, 1) * 0.1
        score += tech.get("fib_score", 0) * (0.1 if score > 0 else -0.1)

    side = "buy" if score > 0.25 else "sell" if score < -0.25 else "hold"
    lots = float(res.get("lots", 0.01)) if res else 0.01
    return {"side": side, "lots": lots, "score": round(score, 3), "tech": tech}