"""ENG-303: Hummingbot V2 risk controller overlay backed by Fahali pre-trade clearance."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ControllerAdjustment:
    spread_multiplier: float
    pause_buy_inventory: bool
    verdict: str
    receipt_hash: str


class FahaliHummingbotRiskController:
    """Dynamically widens spreads or pauses inventory accumulation on Fahali warnings."""

    def __init__(self, base_spread: float = 0.002, elevated_multiplier: float = 2.0, hedge_multiplier: float = 3.5):
        self.base_spread = base_spread
        self.elevated_multiplier = elevated_multiplier
        self.hedge_multiplier = hedge_multiplier

    def compute_adjustment(self, fahali_payload: dict) -> ControllerAdjustment:
        verdict = str(fahali_payload.get("verdict") or fahali_payload.get("posture") or "NORMAL").upper()
        receipt_hash = str(fahali_payload.get("receipt_hash") or fahali_payload.get("receiptHash") or "")
        if verdict in {"HEDGE", "DEFEND", "EXIT", "ESCALATE_TO_CRO_OR_ABORT"}:
            return ControllerAdjustment(
                spread_multiplier=self.hedge_multiplier,
                pause_buy_inventory=True,
                verdict=verdict,
                receipt_hash=receipt_hash,
            )
        if verdict in {"ELEVATED", "REDUCE", "WATCH", "RESIZE_AND_REISSUE"}:
            return ControllerAdjustment(
                spread_multiplier=self.elevated_multiplier,
                pause_buy_inventory=False,
                verdict=verdict,
                receipt_hash=receipt_hash,
            )
        return ControllerAdjustment(
            spread_multiplier=1.0,
            pause_buy_inventory=False,
            verdict=verdict,
            receipt_hash=receipt_hash,
        )

    def effective_spread(self, fahali_payload: dict) -> float:
        adj = self.compute_adjustment(fahali_payload)
        return round(self.base_spread * adj.spread_multiplier, 6)
