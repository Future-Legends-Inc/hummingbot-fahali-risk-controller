"""Let Fahali decide when a Hummingbot market maker may buy.

    class GuardedController(FahaliRiskOverlay, pmm_simple.PMMSimpleController):
        pass

Only a plain yes (CLEAR) lets the bot buy. On a refusal, a yes with limits, no answer in
time, or anything unexpected it stops buying and quotes wider. It never stops selling.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fahali_guard import FahaliClearanceBlockedError, FahaliGuard

logger = logging.getLogger(__name__)

DOLLARS = frozenset({"USD", "USDT", "USDC", "FDUSD", "TUSD", "BUSD", "DAI"})
PRACTICE_EXCHANGES = ("_paper_trade", "_testnet")


@dataclass(frozen=True)
class ControllerAdjustment:
    spread_multiplier: float
    pause_buy_inventory: bool
    verdict: str
    reason: str = ""
    token_id: str = ""


class FahaliHummingbotRiskController:
    """Asks Fahali and turns the answer into a spread and a yes or no to buying."""

    def __init__(
        self,
        base_spread: float = 0.002,
        elevated_multiplier: float = 2.0,
        hedge_multiplier: float = 3.5,
        *,
        api_key: str = "",  # empty: read the FAHALI_API_KEY environment variable
        venue: str = "",  # the exchange; the overlay fills it in from the bot's own settings
        base_url: str = "https://mcp.fahaliai.com",
        timeout_s: float = 5.0,  # per request; a yes takes two requests
        ask_every_s: float = 60.0,
        wait_after_no_s: float = 900.0,
    ):
        self.base_spread = base_spread
        self.elevated_multiplier = elevated_multiplier
        self.hedge_multiplier = hedge_multiplier
        self.api_key = api_key
        self.venue = venue
        self.base_url = base_url
        self.timeout_s = timeout_s
        self.ask_every_s = ask_every_s
        self.wait_after_no_s = wait_after_no_s
        self._answers: dict[tuple[str, str, float], tuple[float, ControllerAdjustment]] = {}

    def compute_adjustment(self, answer: Any) -> ControllerAdjustment:
        """Read Fahali's answer, whole or only its `clearance` part."""
        whole = answer if isinstance(answer, dict) else {}
        part = whole.get("clearance") if "clearance" in whole else whole
        verdict = str((part if isinstance(part, dict) else {}).get("verdict") or "NO_ANSWER")
        reasons = [str(r.get("detail", "")) for r in whole.get("reasons") or [] if isinstance(r, dict)]
        return self._adjust(verdict, " ".join(reasons), str((whole.get("payload") or {}).get("jti") or ""))

    def effective_spread(self, answer: Any) -> float:
        return round(self.base_spread * self.compute_adjustment(answer).spread_multiplier, 6)

    def ask(self, trading_pair: str, buy_notional_usd: float, venue: str = "") -> ControllerAdjustment:
        """Ask about buying this much, or repeat the last answer if it is too soon to ask again. Never raises."""
        question = (trading_pair, self.venue or venue, float(buy_notional_usd))
        ask_again_at, last = self._answers.get(question, (0.0, None))
        if last is not None and time.monotonic() < ask_again_at:
            return last
        try:
            adjustment = self._ask_fahali(*question)
        except FahaliClearanceBlockedError as refusal:
            verdict = "NO_ANSWER" if refusal.code == "FAIL_CLOSED_NETWORK_ERROR" else refusal.verdict
            adjustment = self._adjust(verdict, str(refusal), refusal.jti or "")
        except Exception as error:
            adjustment = self._adjust("NO_ANSWER", f"{type(error).__name__}: {error}")
        refused = adjustment.verdict not in ("CLEAR", "NO_ANSWER")
        wait_s = max(self.ask_every_s, self.wait_after_no_s) if refused else self.ask_every_s
        self._answers[question] = (time.monotonic() + wait_s, adjustment)
        if last is None or last.verdict != adjustment.verdict:
            level = logging.WARNING if adjustment.pause_buy_inventory else logging.INFO
            state = "buying stopped" if adjustment.pause_buy_inventory else "buying allowed"
            logger.log(level, "%s: %s. Fahali: %s, %s", trading_pair, state, adjustment.verdict, adjustment.reason)
        return adjustment

    def _ask_fahali(self, trading_pair: str, venue: str, buy_notional_usd: float) -> ControllerAdjustment:
        base, _, quote = trading_pair.upper().partition("-")
        if quote not in DOLLARS:
            return self._adjust("NOT_ASKED", f"{trading_pair} is not priced in dollars, so the size in dollars is unknown")
        if not venue:
            return self._adjust("NOT_ASKED", "the exchange is not known; set venue")
        guard = FahaliGuard(
            api_key=self.api_key or os.getenv("FAHALI_API_KEY", ""), base_url=self.base_url, timeout_s=self.timeout_s
        )
        answer = guard.clear_order(
            venue=venue, asset_class="crypto", symbols=[base + quote], side="buy", notional_usd=buy_notional_usd
        )
        if answer.verdict == "CLEAR" and answer.sandbox and not venue.endswith(PRACTICE_EXCHANGES):
            return self._adjust("TRIAL_KEY", "a trial key is for paper trading; use an ordinary key", answer.jti)
        return self.compute_adjustment(answer.raw_issuance)

    def _adjust(self, verdict: str, reason: str, token_id: str = "") -> ControllerAdjustment:
        spread = {"CLEAR": 1.0, "CLEAR_WITH_CONSTRAINTS": self.elevated_multiplier}.get(verdict, self.hedge_multiplier)
        return ControllerAdjustment(spread, verdict != "CLEAR", verdict, reason, token_id)


class FahaliRiskOverlay:
    """Put it before a controller built on Hummingbot's MarketMakingControllerBase."""

    fahali: FahaliHummingbotRiskController | None = None
    fahali_adjustment = ControllerAdjustment(1.0, True, "NOT_ASKED", "no answer yet")

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name in ("update_processed_data", "get_levels_to_execute", "create_position_rebalance_order", "executors_to_early_stop"):
            if getattr(cls, name) is not getattr(FahaliRiskOverlay, name):
                raise TypeError(
                    f"{cls.__name__}: another {name} would switch Fahali off. Leave your controller as it is "
                    f"and put FahaliRiskOverlay first: class Guarded(FahaliRiskOverlay, YourController)"
                )
        # Hummingbot runs the first controller class in a file, by name, apart from its own base classes.
        for name, other in getattr(sys.modules.get(cls.__module__), "__dict__", {}).items():
            if (
                name < cls.__name__
                and isinstance(other, type)
                and other in cls.__mro__[1:]
                and other is not FahaliRiskOverlay
                and hasattr(other, "get_levels_to_execute")
                and not other.__name__.endswith("ControllerBase")
            ):
                raise TypeError(
                    f"Hummingbot would load {name} from this file instead of {cls.__name__}, without Fahali. "
                    f"Import the module it comes from, not the class. See the README."
                )

    async def update_processed_data(self) -> None:
        await super().update_processed_data()
        self.fahali = self.fahali or FahaliHummingbotRiskController()
        self.fahali_adjustment = await asyncio.to_thread(
            self.fahali.ask, self.config.trading_pair, float(self.config.total_amount_quote), self.config.connector_name
        )
        self.processed_data["spread_multiplier"] *= Decimal(str(self.fahali_adjustment.spread_multiplier))

    def get_levels_to_execute(self) -> list[str]:
        levels = super().get_levels_to_execute()
        if self.fahali_adjustment.pause_buy_inventory:
            return [level for level in levels if not level.startswith("buy")]
        return levels

    def create_position_rebalance_order(self, side: Any, amount: Decimal) -> Any:
        if self.fahali_adjustment.pause_buy_inventory and side.name == "BUY":
            return None
        return super().create_position_rebalance_order(side, amount)

    def executors_to_early_stop(self) -> list[Any]:
        """Also take back buy orders that are still waiting to be filled."""
        stops = super().executors_to_early_stop()
        if not self.fahali_adjustment.pause_buy_inventory:
            return stops
        from hummingbot.strategy_v2.models.executor_actions import StopExecutorAction

        return stops + [
            StopExecutorAction(controller_id=self.config.id, executor_id=order.id)
            for order in self.executors_info
            if order.is_active and not order.is_trading and str(order.custom_info.get("level_id", "")).startswith("buy")
        ]
