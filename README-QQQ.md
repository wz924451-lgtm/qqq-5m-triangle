# QQQ 5分钟盘中三角形预警 V1.0 — Stock-Pattern 原算法

仅监控 QQQ、仅普通交易时段、仅 5 分钟 K 线。美东周一至周五，自动处理夏令时、节假日、提前收盘。
当前项目不会下单，不连接券商交易接口，只读取行情和发送通知。

## 1. 核心算法及可核实的来源

原作者：Benny Thadikaran；项目 https://github.com/BennyThadikaran/stock-pattern
固定上游 commit: `85c710daa5809f8f85c9e6f3f98ceea200317566` (2025-12-02)。
源码链接：https://github.com/BennyThadikaran/stock-pattern/blob/85c710daa5809f8f85c9e6f3f98ceea200317566/src/utils.py

- `qqq_stock_pattern_utils.py` 是上游 src/utils.py 完整源码，保留 GPL-3.0 许可证；其内容只增加来源注释及两处日内兼容修复：`.days` 改为 `.total_seconds()`。
  否则同一交易日的上下边长度均为 0，遇到有效三角时可能触发 ZeroDivisionError。长度比 1.8 阈值、五个波段规则、三种分类、斜率和价格越界规则全部没有改动。
- `qqq_triangle.py` 直接调用作者的 get_max_min() 和 find_triangles()；没有自写替代三角识别算法。把上游可调波段参数设为 2/2（默认原作者 6/6 较慢），滚动扫描当天完整数据和最近 60/48/36/24/18 根 K 线，便于识别当天后续结构。
- 只使用原作者返回的上下边，推算理论交点。仅在服务器实际时间距离交点大于 0、小于或等于 8 分钟时通知；当前 K 线必须已经收盘，且最新。所有预测线均虚线标出，蓝色实线代表过去的原作者趋势线。
- 相同 A/B/C/D 锚点，或者大部分锚点仍一致的形态，不重复发通知。已发送记录保存在独立的 qqq_intraday_state.json。
- 上游算法原先主要面向较长周期；它固定的价格斜率阈值等可能过滤掉不少 QQQ 5分钟形态。不会擅自降低阈值或伪造信号。模拟识别测试通过，但并未证明真实 QQQ 日内表现。

## 2. 准备行情账号

Alpaca Paper Only 账号可以免费申请（不需要真实交易、不需要入金），入口：https://alpaca.markets/
在 Paper Trading 的 API Keys 创建 API Key 和 Secret；仅填到 GitHub Secrets，不要贴在代码或聊天中。

默认使用实时 IEX 单交易所行情。IEX 并非全美综合行情（SIP），三角形与 TradingView 有可能不同。
如果以后已有实时 SIP 权限，才可把 GitHub Repository Variables 中的 `ALPACA_FEED` 设为 `sip`。
不使用延迟 SIP 或 Yahoo 数据作为实时报警；数据缺失或延迟会停止本轮报警，而不是用旧价继续计算。

## 3. GitHub 安装：原有日线扫描不用改

建议在你现有仓库新增以下文件，或创建一个单独的 QQQ 仓库。
ZIP 解压后：

| 文件（ZIP 内路径） | 上传到 GitHub 的位置 |
| --- | --- |
| qqq_triangle.py | 仓库根目录 |
| qqq_stock_pattern_utils.py | 仓库根目录 |
| requirements-qqq.txt | 仓库根目录 |
| LICENSE-Stock-Pattern.txt | 仓库根目录（请保留原许可） |
| README-QQQ.md | 仓库根目录 |
| test_qqq_triangle.py | 仓库根目录（可选） |
| .github/workflows/qqq_triangle.yml | 同名目录及文件（新建，不覆盖原 scan.yml） |

如 GitHub 的上传界面没有显示隐藏目录 .github，请点 Add file → Create new file，
输入完整文件名 `.github/workflows/qqq_triangle.yml`，再把工作流内容复制进去并 Commit。
也可以使用 ZIP 解压文件，然后使用电脑一次上传对应目录中的文件。

**GitHub → 仓库 Settings → Secrets and variables → Actions → New repository secret：**

1. `ALPACA_API_KEY`：Paper API Key。
2. `ALPACA_SECRET_KEY`：Paper Secret Key。
3. `DISCORD_WEBHOOK`：QQQ通知频道的 webhook 地址（如果旧地址泄露，先在Discord重新生成）。

请勿把任何密钥提交到公开仓库。项目只读取行情和发通知，绝不发送交易订单。

工作流需要对仓库默认分支写入去重状态，确保允许 `GITHUB_TOKEN` 写入内容。文件不包含密钥。
仓库若开启分支保护，允许这个自动去重文件的提交或单独建仓库；否则状态持久化可能失败。
Actions 每5分钟在美东交易时段尝试启动，刻意安排在 5 分钟边界后1分钟。GitHub 可能排队、延迟或者遗漏运行，因此这只适合辅助预警和对照测试，不保证收口前收到。
公开仓库标准 hosted runner 的 Actions 用量通常免费；私人仓库有分钟额度。查看你的账户配额，按具体 GitHub 规则使用；不靠长时间占用 runner 实现实时服务。
如果之后需要稳定的实时流式监控，应将同样的项目放到持续在线的服务器上运行，而非 GitHub Actions 长任务。

## 4. 第一次测试（现在不开盘也可以）

1. GitHub → Actions → QQQ 5m Stock-Pattern triangle。
2. 点击 Run workflow，模式选择 `demo`：无需行情账号或Discord密钥，使用模拟数据运行真正的上游三角算法，生成图像附件。
3. 再用 `test-notification` 模式：只发送明确标注「模拟K线」的Discord图像；只需要配置 Discord Secret。
4. 配置好所有密钥后，正常交易时段选择 `dry-run` 验证真实行情抓取和预警判断（不发送DC）；选择 `scan` 才会执行正常实盘行情通知。
5. 默认定时任务自动 `scan`。不需要再开 TradingView 或电脑。GitHub Actions 测试日志可查每次扫描的最新K线时间和候选数。

默认模式仅有符合交点时间窗口的形态才会发 Discord；没有信号时静默。未获取最新收盘 K 线，本次报错并不发送虚假通知。
网络发送或状态提交失败会在 GitHub Actions 显示失败；若 Discord 已收到消息、而去重提交失败，重试可能重复通知，需要先修复状态持久化。

## 5. 本地/服务器测试（可选）

```bash
python -m pip install -r requirements-qqq.txt
python -m unittest -v test_qqq_triangle.py
python qqq_triangle.py --mode demo
```

本地 `scan` 需要三个环境变量；终端设置后执行 `python qqq_triangle.py --mode scan`。
程序不会把环境变量或 webhook 写入日志或代码。不要运行来自未知来源的替换源码。
本包已用模拟行情跑通真实上游识别函数（对称、上升、下降）与PNG生成；时间窗口、过期行情、数据缺口、日期和去重逻辑均有单元测试。
未使用用户的真实 Alpaca API Key 或 Discord webhook，尚未验证线上实时数据、GitHub 调度及真实频道送达。

## 许可证与参考

上游原始 GPL-3.0 LICENSE 完整随附。该适配项目作为 GPL-3.0 兼容源码提供；可按该许可使用、修改和分发，分发时保留原作者与许可说明。
GitHub 官方定时规则：https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax
GitHub 排队说明：https://docs.github.com/en/actions/how-tos/troubleshoot-workflows
Alpaca 实时数据：https://docs.alpaca.markets/us/docs/market-data-faq
Alpaca 账户：https://docs.alpaca.markets/us/docs/paper-trading
