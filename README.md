# hummingbot-fahali-risk-controller

Your Hummingbot market maker asks [Fahali](https://fahaliai.com) whether it may buy. Unless the answer is a plain yes, it stops buying and quotes wider. It keeps selling.

> **If you downloaded this before 25 December 2026, please replace it.** The old version did not protect you. It could not read Fahali's answers, so it never stopped buying, and nothing connected it to Hummingbot. The file `binance_paper_trade.yml` has been removed because no code read it.

## Set it up

1. Install the package in the Python environment Hummingbot runs in:

   ```bash
   pip install "fahali-guard>=1.1.0,<2"
   ```

2. Copy `fahali_risk_controller.py` into Hummingbot's `controllers` folder.

3. Add a file named `controllers/market_making/pmm_simple_fahali.py`:

   ```python
   from controllers.fahali_risk_controller import FahaliRiskOverlay
   from controllers.market_making import pmm_simple


   class GuardedConfig(pmm_simple.PMMSimpleConfig):
       controller_name: str = "pmm_simple_fahali"


   class GuardedController(FahaliRiskOverlay, pmm_simple.PMMSimpleController):
       pass
   ```

   Import the module, as above, and not the controller class itself. Hummingbot runs the first controller class it finds in the file, and that could be the one without the check. If so, the file refuses to load and says why.

4. Start on a paper-trading or testnet exchange with a trial key. It needs no sign-up, lasts 24 hours and answers 100 questions:

   ```bash
   python -c "from fahali_guard import FahaliGuard; print(FahaliGuard.mint_sandbox_key()['apiKey'])"
   ```

   Put the key in the `FAHALI_API_KEY` environment variable and create a config for the controller `pmm_simple_fahali`.

5. For live trading, get an ordinary key at [app.fahaliai.com/developer](https://app.fahaliai.com/developer). On a real exchange a trial key stops the bot from buying.

The overlay is written for any controller built on Hummingbot's `MarketMakingControllerBase`. It has been tried with `pmm_simple` and `dman_maker_v2`, but not with `pmm_dynamic`.

## What it does with each answer

| Fahali answers | Your bot |
|---|---|
| `CLEAR` | works as usual |
| `CLEAR_WITH_CONSTRAINTS`: a smaller size, spread over time | stops buying, spreads × 2. Waiting buy orders can all fill in one drop, so a market maker can't keep to those limits |
| `BLOCK_ESCALATE` | stops buying, spreads × 3.5 |
| no answer in time, a wrong key, an error, or an answer it doesn't know | stops buying, spreads × 3.5 |

"Stops buying" means three things: no new buy orders, no market buy to rebalance the position, and buy orders still waiting are taken back. Sell orders stay, at the wider spread. On a perpetual market a sell order can open a short position, and that is not checked.

Expect refusals. When coins fall together, Fahali can refuse most of them at once, and a yes with limits is common. It also refuses when many callers ask about the same coin within 15 minutes.

Fahali also emails the owner of an ordinary key about refused orders, at most once a day. In a workspace with a Risk Officer, that person hears about each new refused order instead. A trial key sends none.

## How often it asks

While the answer is yes, once a minute: up to 1,440 questions a day for each pair. After a no it waits 15 minutes. A free key allows 100 questions a day; when they are used up, the answer is no and buying stops. Use a [plan](https://fahaliai.com/pricing) that covers it, or ask less often:

```python
from controllers.fahali_risk_controller import FahaliHummingbotRiskController


class GuardedController(FahaliRiskOverlay, pmm_simple.PMMSimpleController):
    fahali = FahaliHummingbotRiskController(ask_every_s=900)  # 96 questions a day
```

Then the bot may act on an answer that is up to 15 minutes old.

## What it does not do

- It only checks pairs priced in dollars (USD, USDT, USDC and similar). For others, such as ETH-BTC, it does not buy, because it can't tell the size in dollars.
- For a coin Fahali doesn't follow, the answer covers the market as a whole and your limits, not the coin itself.
- While it waits for an answer, at most about 10 seconds, this controller places and cancels nothing.
- A yes is not a promise that a trade will work. Fahali only reads: it can't place orders or move money, and this is not investment advice.

The other settings are in `FahaliHummingbotRiskController`: the two spread multipliers, the exchange, the waiting times and the key.

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest
```

They run against a small web server on your computer that repeats answers recorded from a test copy of Fahali's server (`tests/answers.json`). The overlay was also tried on Hummingbot's own market-making code (December 2026), but not yet in a running Hummingbot.

MIT licence.
