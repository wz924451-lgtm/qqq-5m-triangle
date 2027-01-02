# 午后动态双波段三角 Pinbar 雷达 — 30 标的 / 3m
独立工作流，不修改其他扫描器。移植用户提供的 Pine v6 后台 f_scan()，只读 Alpaca 行情和推送 Discord，不触发下单。
 
**监控池（30）**：QQQ SPY IWM MU SPCX AMD SOXX NVDA TSLA META MSFT AVGO AAPL AMZN GOOGL ORCL LITE COHR MRVL INTC RKLB LRCX MRNA SNDK NBIS CRWV ANT MSTR SMH SOXL。保留指数 ETF 与已核实周一、三、五到期核心标的；其余按近期成交活跃度及波动定期更新。2027-01-02 更新，行情截至 2026-12-31；新增标的已核实近期周度期权到期。保留 SOXX 作为板块观察。若某代码没有 Alpaca 行情，扫描日志显示未更新，不假造数据；不含 SPX。
 
**原始参数**：美东 09:30–13:00 锚定当日上午最高/最低；13:00–15:55 按K线起始时间筛选；3/3 确认 pivot；至少一条边收敛 15% 初始区间；轨距比 ≤0.55、轨距/现价 ≤0.55%；实体≤35%、长影线≥55%、振幅≤14根平均振幅×0.85、触轨容差 25%；每波观察一次及 A+/A 窄幅 Pinbar 一次（同时出现则 Pinbar 优先）；触发后破轨或20分钟重锚最近15根K线，最多2波。上午振幅对照过去20个交易日，至少5个有效历史日；默认只打分级标签，不硬过滤。原源码标题虽然写“SPY共振”，后台 f_scan 并未实际要求 SPY 同时触发，故未人为增加共振过滤。Pinbar 标为“形态确认”，不代表方向确定或真实成交。原图的历史标签没有完全复刻；发送的是当时已确认的3m图与上下轨，CSV保留信号供复盘。
 
**时间**：美东12:37启动一次正常交易日任务，重复读取已收盘3分钟K线，下午13:00起通知；北京时间冬令时02:00、夏令时01:00起。美东15:54开始的最后一个符合窗口的3分钟K线在15:57收盘。临时延迟或数据缺口不补发旧信号。每次运行内去重；重启恰好遇到同一最新信号可能重复。不是持续在线 VPS，Actions 可能排队、终止或错过。Alpaca IEX 免费数据仅单交易所，和TV全市场数据不同；上午覆盖率不足90%或最新K线未到则跳过。无真实 API 凭据无法验证在线送达或与TV逐根一致。

### 设置
在本仓库 Settings → Secrets and variables → Actions，新建 **AFTERNOON_RADAR_WEBHOOK**，值为用户指定 Discord webhook。使用已有 **ALPACA_API_KEY** 和 **ALPACA_SECRET_KEY**；如没有则从 Alpaca Paper 账户申请。默认 ALPACA_FEED=iex；只有已获实时SIP权限才设置sip。所有密钥仅存 Secrets；不提交到公开仓库。
 
Actions → 午后双波段三角 Pinbar 雷达 (30标的)，Run workflow：
- demo：模拟数据和真实引擎，生成PNG附件，不发DC。
- test-notification：发送明确标注模拟测试的图，仅需Webhook。
- dry-run：开盘时只获取数据、计算一次，不发DC；不开盘退出。
- live：按上述下午窗口监控并带图推送；定时任务默认live。
 
事件 CSV 不含实际交易或利润。若同频道同时使用TV通知，应注意可能出现重复提醒。
