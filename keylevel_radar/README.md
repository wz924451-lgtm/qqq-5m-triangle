# 3-minute support/resistance confirmation radar
Independent research implementation; no order placement and no performance claims.
- 3-minute **closed** bars; first 5-minute range is a level, not a 5-minute signal.
- The SR engine is copied from the prior Futu SRV2 V4.3.1 adaptation (MPL-2.0): confirmed 10-left/10-right pivot, 20 latest pivots, channel width 10% of 300-bar high-low range, at least 2 touches, top 5 zones. Multi-timeframe levels (3/5/15/30/120 minutes, day/week/month), prior regular-session high/low/close and premarket levels when available. Different data providers/aggregation can differ from the broker.
- Pin bar at a known level, separated retests, closed bar break; alternatively contracting triangle and a close outside its boundary near a known key level. Broad-market direction and sector direction must agree; stocks must have relative opening-session strength/weakness. These exact thresholds are hypotheses, not verified copies of a discretionary trader.
- Reference close, invalidation beyond the needle/other triangle boundary, next key levels or labeled R reference if unavailable. No automated trading, no options execution or implied win rate; holding time and net returns need a separate backtest.
- Yahoo Finance minute feed, best effort, many symbols can be delayed or missing. Incomplete/stale signals are suppressed. Not an exchange-certified real-time data feed.
- Requirements: Python 3.11+, pandas, numpy, matplotlib. Run `python -m unittest -v test_radar.py`; `python radar.py --check-data`; `python radar.py --once` (dry-run); `python radar.py --live` (local session monitoring). Set `KEYLEVEL_DISCORD_WEBHOOK` securely outside the repository; never commit a webhook.
- Watchlist defaults to the 30-symbol public radar set; SPX, QQQ, SPY, SOXX context. The watchlist can be overridden with `--symbols "QQQ SPY ..."`.
- Signal chart and Discord alerts are research observations. No daily routine notifications.
