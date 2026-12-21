# 美股日线双十字星

[查看每日筛选](https://github.com/wz924451-lgtm/qqq-5m-triangle/actions/workflows/doji500.yml)　[查看一年回测](https://github.com/wz924451-lgtm/qqq-5m-triangle/actions/workflows/doji500-backtest.yml)

两项任务独立运行，原有三角形任务的时间和配置保持不变。这里只获取行情和发送形态提醒，没有下单接口。

## 每日筛选与通知

美东交易日 16:43 首次检查，18:43 再检查一次，按美东日期和代码去重。调度时间由 GitHub Actions 决定，可能延后。美股休市或正常交易时段结束未满 25 分钟时，定时任务跳过。美东冬令时首次对应北京时间次日 05:43，夏令时为 04:43。

1. 使用 Nasdaq Trader 的 Nasdaq 上市和其他交易所上市名单。排除 ETF、测试代码以及按名称能识别的权证、优先股、基金等。保留普通股和主要存托凭证。
2. 使用 Alpaca SIP 拆股调整日线。以每日 VWAP 乘成交量估算当日成交额，取最近 20 个交易日的平均值，按降序取前 500，要求 20 日均有数据。最新交易日覆盖率低于 90% 时中止。
3. 每天要求最高价大于最低价，且开盘价与收盘价的绝对差不超过当天高低价差的 10%。连续两个交易日满足即入选。通知只发刚满两天的标的，连续第三天及以后仍计入研究。
4. 消息列出代码、排名、20 日平均成交额和两天的共同上界及下界。没有新增形态不发消息。发送成功后才记录确认，每个交易日按股票代码去重。GitHub 缓存被清理或确认丢失时，手动重跑有重复推送的可能。

在 [Actions Secrets](https://github.com/wz924451-lgtm/qqq-5m-triangle/settings/secrets/actions) 配置 ALPACA_API_KEY、ALPACA_SECRET_KEY 和 DOJI_DISCORD_WEBHOOK。缺少专用通知地址时，仅在原 DISCORD_WEBHOOK 的标识与指定目标一致并通过 Discord 校验后才可使用。更换目标时应同时更新标识校验值。凭据不要放在仓库、报告或手动运行参数中。

手动运行每日任务时，选择 preview 只做预览，check 只核对频道，notify 补发最近已完成交易日尚未确认的提醒。查看运行页摘要或下载排名、信号及消息预览。推送代码不会触发 Discord 发信。

## 历史回测

在回测页选 Run workflow。统计最近 252 个已具备次日行情的信号日，每日重新排名。使用当次下载的在市名单，已退市证券可能遗漏，存在幸存者偏差。日线和分钟线对个别成交的汇总规则可有区别。

次日正常交易时间内，第一根收在整个两日区间外的 1 分钟线确定方向。上破做多，下破做空，开盘跳空也要等待第一分钟收完。下一分钟开盘成交，每个标的当日只交易一次，最后一分钟收盘平仓。收盘以前未触发或最后一分钟才触发的信号不交易。全天报价少于 90%、缺第一根或最后一根、缺紧邻的进场分钟时单独标为缺失。半日市按实际收盘时间处理。未设置止盈或止损。

收益按标的价格计算，假设往返成本为进场金额的 0.05%。未还原可借券数量、借券费及额外滑点。每笔收益等权平均，不能直接作为账户收益或期权收益。

### 查看回测文件

- top500.csv 和 signals.csv 是最近完成交易日的排名和形态。three=True 表示至少连三天。
- historical_signals.csv 是所有历史两日形态。trades.csv 包含交易、未触发和数据不足的记录。筛选 length=2、fresh=True 可还原实际通知规则。
- summary.csv 中 2d_first_alert 对应通知，2d_first_long 和 2d_first_short 为方向拆分。2d_first_last_open 以末分钟开盘价模拟平仓。2d 和 3d 分别独立按最近两天和三天的完整区间回测，可能有重叠，不可相加。
- 收益和胜率列以百分数表示。body1、body2 为小数比例。原始输出保留 30 天。

本地离线测试使用 Python 3.12 运行 `python -m unittest discover -s doji500 -v`。

数据说明见 [Alpaca 历史行情](https://docs.alpaca.markets/us/reference/stockbars)、[日线聚合规则](https://docs.alpaca.markets/us/docs/market-data-faq)、[Nasdaq Trader 证券目录](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)。
