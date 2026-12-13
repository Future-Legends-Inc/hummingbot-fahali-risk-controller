from fahali_risk_controller import FahaliHummingbotRiskController


def test_hedge_widens_spread_and_pauses_inventory():
    ctrl = FahaliHummingbotRiskController(base_spread=0.002)
    adj = ctrl.compute_adjustment({"verdict": "HEDGE", "receipt_hash": "c" * 64})
    assert adj.pause_buy_inventory is True
    assert adj.spread_multiplier == 3.5
    assert ctrl.effective_spread({"verdict": "HEDGE"}) == 0.007


def test_elevated_widens_spread_without_full_pause():
    ctrl = FahaliHummingbotRiskController(base_spread=0.002)
    adj = ctrl.compute_adjustment({"posture": "ELEVATED", "receiptHash": "d" * 64})
    assert adj.pause_buy_inventory is False
    assert adj.spread_multiplier == 2.0
    assert ctrl.effective_spread({"posture": "ELEVATED"}) == 0.004


def test_normal_keeps_base_spread():
    ctrl = FahaliHummingbotRiskController(base_spread=0.002)
    adj = ctrl.compute_adjustment({"posture": "NORMAL"})
    assert adj.pause_buy_inventory is False
    assert adj.spread_multiplier == 1.0
