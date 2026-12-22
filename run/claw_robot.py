# run/claww_robot.py
import logging
import time
import hashlib
import json
import random
from typing import Dict, Any
import time
import numpy as np
import newsfeeder
import joblib

from train_scorer import get_embedding
# Core Pipeline Imports
from core.filter import NewsFilter
from core.llm_router import LLMRouter
from core.risk_manager import RiskManager
from core.security import SecurityManager
from core.tech import tech_score
from executors.mt5_relay import MT5Relay
from utils.parsers import extract_json

NEWS_INTERVAL = 60
logger = logging.getLogger("avangarde.robot")

class OpenClawRobot:
    def __init__(self, config: Dict[str, Any], redis_client):
        self.config = config
        self.redis = redis_client
        
        # 1. Pipeline Components
        self.filter = NewsFilter(config)
        self.brain = LLMRouter(config)
        self.risk = RiskManager(config.get('trading', {}).get('risk', {}))
        self.executor = MT5Relay(config)
        self.security = SecurityManager(config)

        # 2. Redis Keys
        self.Q_MAIN = "breaking_news"
        self.Q_PROC = "processing_buffer" 
        self.Q_RETRY = "retry_schedule"   
        self.Q_RDATA = "retry_data"       
        self.Q_DLQ = "dead_letter_queue"
        # news interval
        self._last_news_at = time.monotonic() - NEWS_INTERVAL
        # 3. Setup Internal Logic
        self._init_lua_scripts()
        try:
            self.scorer = joblib.load("/data/scorer.joblib")
        except Exception:
            self.scorer = None

    def _init_lua_scripts(self):
        """Define and register the Fresh-First priority logic."""
        lua_script = """
        local retry_key, retry_data_key, main_key = KEYS[1], KEYS[2], KEYS[3]
        local now = ARGV[1]

        -- 1. HOT PATH: Fresh news is king (O(1))
        local fresh_data = redis.call('RPOP', main_key)
        if fresh_data then return fresh_data end

        -- 2. IDLE PATH: Only check retries if the main queue is dry
        local due = redis.call('ZRANGEBYSCORE', retry_key, 0, now, 'LIMIT', 0, 1)
        if #due > 0 then
            local eid = due[1]
            local data = redis.call('HGET', retry_data_key, eid)
            redis.call('ZREM', retry_key, eid)
            redis.call('HDEL', retry_data_key, eid)
            return data
        end
        return nil
        """
        self.lua_tick = self.redis.register_script(lua_script)
      
    def _maybe_fetch_news(self):
        now = time.monotonic()
        if now - self._last_news_at < NEWS_INTERVAL:
            return
    
        self._last_news_at = now
        try:
            count = newsfeeder.fetch_and_push(self.redis)
            if count:
                logger.info("newsfeeder pushed %d items", count)
        except Exception as e:
            logger.warning("newsfeeder error: %s", e)


    def tick(self, is_emergency: bool = False):
        """Main Loop Cycle: Pull, Process, Cleanup."""
        # Atomic Pop (Priority: News > Retries)
        self._maybe_fetch_news()
        event = self.lua_tick(
            keys=[self.Q_RETRY, self.Q_RDATA, self.Q_MAIN], 
            args=[time.time()]
        )
        
        if not event:
            return
        logger.info(f"📥 Popped event (len={len(event)})")
        # Unique ID for this processing attempt
        eid = hashlib.md5(f"{event}{time.time()}".encode()).hexdigest()
        self.redis.hset(self.Q_PROC, eid, event)

        # Archive for 7 days
        # Archive for 7 days (only if not already present)
        now = time.time()
        self.redis.zadd("breaking_news_archive", {event: now}, nx=True)  # NX = don't recent score
        self.redis.expire("breaking_news_archive", 7 * 24 * 3600)
    
        try:
            # Run the trading pipeline
            logger.info(f"▶ Starting pipeline for eid={eid[:8]}")
            self._execute_pipeline(eid, event, is_emergency)

            # Atomic Cleanup on Success
            pipe = self.redis.pipeline()
            pipe.hdel(self.Q_PROC, eid)
            pipe.hdel("retry_counts", eid)
            pipe.execute()

        except Exception as e:
            logger.error(f"🔥 Pipeline Error {eid}: {e}")
            self._handle_failure(eid, event)

    def _execute_pipeline(self, eid: str, raw_data: str, is_emergency: bool):
        """Logic Flow: Filter -> Brain -> Security -> Risk -> Execute."""
        
        # 1. Noise Reduction
        if not self.filter.is_relevant(raw_data):
            return

        # 2. AI Analysis
        raw_res = self.brain.get_decision(raw_data, context=None, is_emergency=is_emergency)
        res = extract_json(raw_res)

        if res and res.get('decision') not in ["HOLD", None]:
            # 3. Security & Integrity Audit
            # Check rate limits (Max trades per minute)
            if not self.security.check_rate_limit(self.redis, "system_wide_trades"):
                logger.warning(f"🛑 Security: Rate limit tripped for {eid}")
                return

            # Log decision reasoning to the audit log
            self.security.log_decision(eid, raw_data, res)

            # 4. Financial Risk Check
            current_lots = float(self.redis.get("active_exposure") or 0)
            if self.risk.validate_trade(res, current_lots):
                
                # 5. Execution (MT5 Relay)
                if self.executor.fire(res):
                    self._log_trade_to_redis(res)

    def _log_trade_to_redis(self, res: Dict):
        """Update dashboard stats and trade history."""
        self.redis.incr("total_trades")
        trade_log = json.dumps({
            "t": time.time(), 
            "d": res['decision'], 
            "p": res['pair'], 
            "c": res['confidence']
        })
        self.redis.lpush("trade_history", trade_log)
        self.redis.ltrim("trade_history", 0, 99)
        logger.info(f"🚀 Trade Executed: {res['pair']} {res['decision']}")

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
            score += tech.get("rsi_score", 0) * 0.3
            score += np.sign(tech.get("alpha", 0)) * min(abs(tech.get("alpha", 0)) / 5, 1) * 0.1
            score += tech.get("fib_score", 0) * (0.1 if score > 0 else -0.1)

        if self.scorer is not None:
            emb = get_embedding(text, self.config)
            if emb:
                ml_prob = self.scorer.predict_proba([emb])[0]
                # blend: shift score by how much the model leans BUY vs not
                score += (ml_prob[1] - 0.5) * 0.4
    
        side = "buy" if score > 0.15 else "sell" if score < -0.15 else "hold"
        lots = float(res.get("lots", 0.01)) if res else 0.01
        return {"side": side, "lots": lots, "score": round(score, 3), "tech": tech}

    def _handle_failure(self, eid: str, event: str):
        """Manages exponential backoff retries for failed LLM/API calls."""
        count = int(self.redis.hget("retry_counts", eid) or 0) + 1
        
        if count > 3: # Max Retries
            logger.critical(f"💀 Event {eid} moved to Dead Letter Queue.")
            self.redis.lpush(self.Q_DLQ, event)
        else:
            # Exponential delay: 4s, 8s, 16s...
            delay = (2 ** count) * 2.0 
            pipe = self.redis.pipeline()
            pipe.zadd(self.Q_RETRY, {eid: time.time() + delay})
            pipe.hset(self.Q_RDATA, eid, event)
            pipe.hset("retry_counts", eid, count)
            pipe.execute()
            
        self.redis.hdel(self.Q_PROC, eid)
