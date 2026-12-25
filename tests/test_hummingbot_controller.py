"""What the controller does with the answers Fahali's server really gives."""
from __future__ import annotations

import asyncio
import sys
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from fahali_risk_controller import FahaliHummingbotRiskController, FahaliRiskOverlay
from fahali_stub import ANSWERS, FahaliStub

ANSWER_TO_BEHAVIOUR = [
    # answer, spread multiplier, buying paused
    ("clear", 1.0, False),
    ("clear_with_limits", 2.0, True),
    ("blocked", 3.5, True),
    ("feeds_down", 3.5, True),
    ("over_the_firms_limit", 3.5, True),
    ("wrong_key", 3.5, True),
]


@pytest.mark.parametrize("answer, spread, paused", ANSWER_TO_BEHAVIOUR)
def test_it_reads_the_whole_answer(answer, spread, paused):
    adjustment = FahaliHummingbotRiskController().compute_adjustment(ANSWERS[answer]["body"])
    assert (adjustment.spread_multiplier, adjustment.pause_buy_inventory) == (spread, paused)


@pytest.mark.parametrize("answer, spread, paused", ANSWER_TO_BEHAVIOUR[:5])
def test_it_reads_the_clearance_part_alone(answer, spread, paused):
    adjustment = FahaliHummingbotRiskController().compute_adjustment(ANSWERS[answer]["body"]["clearance"])
    assert (adjustment.spread_multiplier, adjustment.pause_buy_inventory) == (spread, paused)


@pytest.mark.parametrize("nothing_useful", [None, {}, "CLEAR", {"clearance": None}, {"verdict": None}, {"clearance": {"verdict": "SOMETHING_NEW"}}])
def test_no_answer_or_an_unknown_one_stops_buying(nothing_useful):
    adjustment = FahaliHummingbotRiskController().compute_adjustment(nothing_useful)
    assert (adjustment.spread_multiplier, adjustment.pause_buy_inventory) == (3.5, True)


def test_the_spread_follows_the_answer():
    controller = FahaliHummingbotRiskController(base_spread=0.002)
    assert [controller.effective_spread(ANSWERS[a]["body"]) for a in ("clear", "clear_with_limits", "blocked")] == [0.002, 0.004, 0.007]


def controller_for(fahali, **settings):
    return FahaliHummingbotRiskController(**{"api_key": "a-key", "base_url": fahali.url, "venue": "binance", **settings})


@pytest.mark.parametrize("answer, spread, paused", ANSWER_TO_BEHAVIOUR)
def test_it_asks_the_server_itself(answer, spread, paused):
    with FahaliStub(answer) as fahali:
        adjustment = controller_for(fahali).ask("BTC-USDT", 1000)
    assert (adjustment.spread_multiplier, adjustment.pause_buy_inventory) == (spread, paused)
    sent = fahali.asked[0]
    assert (sent["venue"], sent["symbols"], sent["side"], sent["max_notional_usd"]) == ("binance", ["BTCUSDT"], "buy", 1000.0)


def test_buying_stops_when_the_server_is_slow_or_away():
    with FahaliStub("clear", wait_s=1.0) as fahali:
        assert controller_for(fahali, timeout_s=0.2).ask("BTC-USDT", 1000).pause_buy_inventory is True
        controller = controller_for(fahali)
    assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is True


def test_buying_stops_without_a_key(monkeypatch):
    monkeypatch.delenv("FAHALI_API_KEY", raising=False)
    adjustment = FahaliHummingbotRiskController(venue="binance").ask("BTC-USDT", 1000)
    assert adjustment.pause_buy_inventory is True and "api_key" in adjustment.reason


def test_buying_stops_when_the_exchange_is_not_known():
    adjustment = FahaliHummingbotRiskController(api_key="a-key").ask("BTC-USDT", 1000)
    assert adjustment.pause_buy_inventory is True and "venue" in adjustment.reason


def test_a_trial_key_may_only_trade_on_paper():
    with FahaliStub("trial_key_clear") as fahali:
        assert controller_for(fahali, venue="binance_paper_trade").ask("BTC-USDT", 1000).pause_buy_inventory is False
        assert controller_for(fahali, venue="binance").ask("BTC-USDT", 1000).pause_buy_inventory is True


def test_a_pair_not_priced_in_dollars_is_not_asked_about():
    with FahaliStub("clear") as fahali:
        assert controller_for(fahali).ask("ETH-BTC", 1000).pause_buy_inventory is True
    assert fahali.asked == []


def test_it_asks_once_a_minute_and_not_every_second():
    with FahaliStub("clear") as fahali:
        controller = controller_for(fahali, ask_every_s=0.4)
        for _ in range(5):
            assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is False
        assert len(fahali.asked) == 1
        fahali.answer = "blocked"
        time.sleep(0.5)
        assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is True
        assert len(fahali.asked) == 2


@pytest.mark.parametrize("answer", ["blocked", "clear_with_limits"])
def test_after_a_no_it_waits_longer(answer):
    """Fahali emails the owner of the key about every refused order."""
    with FahaliStub(answer) as fahali:
        controller = controller_for(fahali, ask_every_s=0.1, wait_after_no_s=0.6)
        for _ in range(4):
            assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is True
            time.sleep(0.12)
        assert len(fahali.asked) == 1
        fahali.answer = "clear"
        time.sleep(0.3)
        assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is False


def test_after_no_answer_it_asks_again_at_the_usual_pace():
    with FahaliStub("clear", wait_s=1.0) as fahali:
        controller = controller_for(fahali, timeout_s=0.1, ask_every_s=0.2, wait_after_no_s=60)
        assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is True
        fahali.wait_s = 0
        time.sleep(0.25)
        assert controller.ask("BTC-USDT", 1000).pause_buy_inventory is False


def test_a_larger_order_or_another_exchange_is_a_new_question():
    with FahaliStub("clear") as fahali:
        controller = controller_for(fahali, venue="")
        for size, exchange in ((1000, "binance"), (1000, "binance"), (9000, "binance"), (1000, "okx")):
            controller.ask("BTC-USDT", size, exchange)
    assert [(q["max_notional_usd"], q["venue"]) for q in fahali.asked] == [(1000.0, "binance"), (9000.0, "binance"), (1000.0, "okx")]


class MarketMaker:
    """The four methods of Hummingbot's MarketMakingControllerBase that the overlay works on."""

    def __init__(self):
        self.config = SimpleNamespace(id="mm", connector_name="binance", trading_pair="BTC-USDT", total_amount_quote=Decimal("1000"))
        self.processed_data = {}
        self.executors_info = [
            SimpleNamespace(id="waiting to buy", is_active=True, is_trading=False, custom_info={"level_id": "buy_0"}),
            SimpleNamespace(id="already bought", is_active=True, is_trading=True, custom_info={"level_id": "buy_1"}),
            SimpleNamespace(id="closed", is_active=False, is_trading=False, custom_info={"level_id": "buy_0"}),
            SimpleNamespace(id="waiting to sell", is_active=True, is_trading=False, custom_info={"level_id": "sell_0"}),
        ]

    async def update_processed_data(self):
        self.processed_data = {"reference_price": Decimal("100000"), "spread_multiplier": Decimal("1")}

    def get_levels_to_execute(self):
        return ["buy_0", "buy_1", "sell_0", "sell_1"]

    def create_position_rebalance_order(self, side, amount):
        return (side.name, amount)

    def executors_to_early_stop(self):
        return []


class Guarded(FahaliRiskOverlay, MarketMaker):
    pass


@pytest.fixture(autouse=True)
def hummingbots_stop_action(monkeypatch):
    """The one name the overlay takes from Hummingbot itself."""
    monkeypatch.setitem(
        sys.modules, "hummingbot.strategy_v2.models.executor_actions", SimpleNamespace(StopExecutorAction=lambda **order: order)
    )


BUY, SELL = SimpleNamespace(name="BUY"), SimpleNamespace(name="SELL")


@pytest.mark.parametrize("answer, spread, paused", ANSWER_TO_BEHAVIOUR)
def test_the_overlay_steers_the_market_maker(answer, spread, paused):
    with FahaliStub(answer) as fahali:
        bot = Guarded()
        bot.fahali = controller_for(fahali)
        asyncio.run(bot.update_processed_data())
    assert bot.processed_data["spread_multiplier"] == Decimal(str(spread))
    assert bot.get_levels_to_execute() == (["sell_0", "sell_1"] if paused else ["buy_0", "buy_1", "sell_0", "sell_1"])
    assert bot.create_position_rebalance_order(BUY, 1) == (None if paused else ("BUY", 1))
    assert bot.create_position_rebalance_order(SELL, 1) == ("SELL", 1)
    assert bot.executors_to_early_stop() == ([{"controller_id": "mm", "executor_id": "waiting to buy"}] if paused else [])


def test_the_overlay_does_not_buy_before_the_first_answer():
    bot = Guarded()
    assert bot.get_levels_to_execute() == ["sell_0", "sell_1"]
    assert bot.create_position_rebalance_order(BUY, 1) is None


def test_the_overlay_takes_exchange_and_size_from_the_bots_own_settings(monkeypatch):
    monkeypatch.setenv("FAHALI_API_KEY", "key-from-the-environment")
    with FahaliStub("clear") as fahali:
        bot = Guarded()
        bot.config.connector_name = "okx_perpetual"
        bot.fahali = FahaliHummingbotRiskController(base_url=fahali.url)
        asyncio.run(bot.update_processed_data())
    assert (fahali.asked[0]["venue"], fahali.asked[0]["max_notional_usd"]) == ("okx_perpetual", 1000.0)
    assert fahali.keys == ["Bearer key-from-the-environment"]


def test_the_overlay_does_not_need_a_module_to_look_into():
    """Some tools load a file without registering it as a module."""
    exec("class Loaded(Overlay, Maker): ...", {"Overlay": FahaliRiskOverlay, "Maker": MarketMaker, "__name__": "never_registered"})


def test_the_overlay_must_come_first():
    with pytest.raises(TypeError, match="FahaliRiskOverlay first"):
        class Backwards(MarketMaker, FahaliRiskOverlay):
            pass


def test_a_controller_that_would_switch_the_overlay_off_is_refused_at_start():
    with pytest.raises(TypeError, match="get_levels_to_execute"):
        class BuysAnyway(FahaliRiskOverlay, MarketMaker):
            def get_levels_to_execute(self):
                return ["buy_0"]


@pytest.mark.parametrize("line, refused", [
    ("from maker import PMMSimpleController", True),
    ("from maker import PMMSimpleController as Zebra", False),
    ("import maker; from maker import MarketMakingControllerBase", False),
    ("import maker; A_TABLE = type('Table', (), {'__eq__': lambda self, other: 1 / 0})()", False),
])
def test_a_file_from_which_hummingbot_would_load_the_unguarded_controller_is_refused(tmp_path, monkeypatch, line, refused):
    """Hummingbot takes the first controller class in a file, by name, and skips only its own base classes."""
    (tmp_path / "maker.py").write_text(
        "class MarketMakingControllerBase:\n"
        "    async def update_processed_data(self): ...\n"
        "    def get_levels_to_execute(self): return []\n"
        "class PMMSimpleController(MarketMakingControllerBase): ...\n"
    )
    (tmp_path / "guarded.py").write_text(
        f"from fahali_risk_controller import FahaliRiskOverlay\n{line}\nimport maker as m\n"
        "class PMMSimpleGuarded(FahaliRiskOverlay, m.PMMSimpleController): ...\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("maker", "guarded"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    if refused:
        with pytest.raises(TypeError, match="would load PMMSimpleController"):
            __import__("guarded")
    else:
        __import__("guarded")
