# 美股日线双十字星

[查看每日筛选](https://github.com/wz924451-lgtm/qqq-5m-triangle/actions/workflows/doji500.yml)　[查看一年回测](https://github.com/wz924451-lgtm/qqq-5m-triangle/actions/workflows/doji500-backtest.yml)

筛选和各项研究独立运行，原有三角形任务的时间和配置保持不变。这里只获取行情和发送形态提醒，没有下单接口。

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

## 高低位与两段历史对照

[高低位回测](https://github.com/wz924451-lgtm/qqq-5m-triangle/actions/workflows/doji500-levels.yml) 读取现有回测的逐笔记录，只处理首次连续两天十字星。研究任务只读行情，无定时执行、发信或下单步骤。日常筛选仍推送所有刚满两天的形态。

参照区间固定为第一根十字星之前的完整 20 个交易日，两根十字星均不计入。两种定义单独统计，同一笔可能同时入选，不能相加。

- position 看影线极值。两日最高价严格超过参照区间最高价标为 high，最低价严格低于参照区间最低价标为 low。两边均突破标为 both，不并入任一方向。
- zone 看两天收盘。两次收盘都达到参照区间自下向上 80% 的价位或更高标为 high，都在 20% 价位或以下标为 low。这里指价格区间的位置，与历史收盘价的百分位排名不同。
- middle 表示未满足该定义，unverified 表示缺少完整参照期或形态复核未通过。后者仅计入未筛选的原基准。
- long 和 short 由次日最早收出两日区间的一分钟线决定。若先向上突破，之后跌破低点也不会计入 short。所有收益均按正股计算。

在 Run workflow 中可填基准历史回测的运行编号，留空选最近一次成功的历史回测。若基准产物已过期，先重跑一次历史回测。勾选 validate 可再测此前 252 个信号日。较早区间的最后平仓日等于基准首个信号日，两段交易日不重叠。两段都用下载时的证券目录，历史退市样本可能遗漏。

positions.csv 和 level_summary.csv 分别是基准的逐笔位置与汇总，recent_positions.csv 是最近一次可用扫描的新形态。earlier_positions.csv 和 earlier_summary.csv 是较早区间。汇总中方向为 all 的行保留未触发和行情缺失数量，按方向拆分的行只统计已成交记录。

earlier_coverage.csv 核对较早年份每一条信号的应有与实有分钟数。原因按全天无记录、缺开收盘、缺开盘、缺收盘、分钟覆盖率不足 90%、缺进场分钟的顺序归类，互不重复。earlier_complete_summary.csv 额外只用每一分钟均有记录的样本。若较早年份不合格信号多于 15%，任务发出警告并保留核查文件，入场条件、行情要求和成本假设保持原样。出现警告时需同时查看缺失比例和完整分钟子样本，避免把有数据的交易视为全部信号。

本地离线测试使用 Python 3.12 运行 `python -m unittest discover -s doji500 -v`。

数据说明见 [Alpaca 历史行情](https://docs.alpaca.markets/us/reference/stockbars)、[日线聚合规则](https://docs.alpaca.markets/us/docs/market-data-faq)、[Nasdaq Trader 证券目录](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)。
