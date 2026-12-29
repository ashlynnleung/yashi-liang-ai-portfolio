# DTW Phase 1：行业形态匹配信号验证

用最少的代码验证一个问题：**与“走强前夕”形态 DTW 距离最小的行业，未来一周超额收益是否真的更高。**

数据落本机 Docker 的 Postgres，增量拉取；带一个 Web 调试台，用来拉数据、看数据、调参数、看结果。

## 结论（2026-12-11）

**三条验收标准全部未通过，信号不复现。**

| 指标 | 结果 |
| --- | --- |
| Group 0 周均超额收益 | -0.072% |
| Group 0 - Group 2（全样本） | -0.071% / 周 |
| Group 0 - Group 2（样本外 2024 起） | -0.108% / 周 |
| 12 组参数（阈值 × 带宽）扫描 | -0.129% ~ +0.035% / 周，无一显著 |

关键发现：按设计文档伪代码直接实现（模板只按结束日过滤）会得到 **+1.347%/周** ——那是前视偏差。
模板的“走强”标签要未来 5 个交易日才确认，而结束于调仓日前 1~4 日的模板，其序列与当前序列几乎重合、
入选条件又取决于被测那一周，等于“已知会涨”。改成“标签兑现后才可用”后效果归零。
详见 `outputs/validation_report.md` 的对照实验。

第二个发现：**DTW 距离基本就是 20 日波动率的代理。** 逐调仓日做截面 Spearman 检验，
平均相关 **0.917**、99.8% 的调仓日超过 0.5（`outputs/vol_proxy_report.md`）。
按判读标准做标准化修正后：

| 口径 | 距离~波动率相关 | G0−G2（全样本） | 样本外 |
| --- | --- | --- | --- |
| 原始 | 0.917 | -0.071% | -0.108% |
| z-score（序列内） | 0.009 | -0.086% | -0.054% |
| 波动率标准化（60 日） | 0.302 | +0.108% | -0.052% |

波动率成分被压掉后信号仍不出现，说明问题不在幅度，更可能在模板定义（“走强前夕”这个标签本身
没有预测力）或时间尺度（20 日模板 vs 周频调仓）。

## 验证计划执行（2026-12-11，详见 `outputs/plan_steps_report.md`）

按“相似度变换 → 时间尺度矩阵 → 标签与模板库”顺序执行（`python plan_steps.py`）：

1. **相似度变换**：按研报口径把分组依据换成 1/(1+距离) 的截面 Z-Score，分组与原始距离
   **完全一致**（逐组收益差异为 0）。这是数学必然——复合变换仍是单调的，排序分组不受影响。
   基线干净，后续变化可归因于改动本身。
2. **时间尺度矩阵**：9 组（L10/20/40 × W3/5/10，60 日波动率标准化）全部远低于 0.5%/周验收线；
   7 组同号，但其中 6 组是“双双为负”，唯一双双为正的是 L20/W10（+0.120%/+0.087%）。
3. **分位数标签（前 20%）+ 滚动 5 年模板库**：在 L20/W10 上最好为 +0.158%（样本外 +0.084%），
   不到验收线的 1/3；滚动库在 W5 有帮助、在 W10 反而略差，无稳定贡献。
   **未达积极信号标准，第四步（换申万数据）不触发。**

## 环境准备

```bash
# 1) 起数据库（本机 Docker，容器 familyfinance-pg，端口 5433）
docker compose up -d

# 2) 装依赖
pip install -r requirements.txt

# 3) 建表 + 首次全量拉取（约 20 秒）
python -c "from data_loader import sync_latest; sync_latest()"
```

## 两种用法

**命令行**（会先增量同步再跑完整回测，含稳健性/对照实验，约 1~2 分钟）：

```bash
python run_phase1.py            # 先增量同步
python run_phase1.py --no-sync  # 跳过同步，直接用库里的数据
python diagnostics.py           # 波动率假说诊断（约 40 秒）
python diagnostics.py --fix     # 诊断 + 三种标准化口径的修正对比（约 3~4 分钟）
```

**Web 调试台**：

```bash
python webapp.py     # 打开 http://127.0.0.1:8823
```

页面三个标签页：

| 标签 | 能做什么 |
| --- | --- |
| 数据 | 「拉取最新数据」增量同步（通常 +0 行，5~10 秒）；看最近 N 日归一化走势图、入库行数与最新日期 |
| 回测 | 改模板长度/未来窗口/阈值/带宽/分组数/样本外起点，一键跑；自动轮询进度，出指标卡、分组表、累计收益图 |
| 诊断 | 一键跑波动率假说检验，出平均截面 Spearman、判读结论和距离-波动率散点图（同参数下复用缓存，秒回） |
| 历史 | 每次回测都存库，点一条即可回看当时的参数、指标、曲线 |

### 桌面快捷方式

桌面上的 **「DTW Phase 1 调试台」** 一键完成：检查/启动 Postgres 容器 → 后台启动后端（无窗口）→
用 Chrome 打开 `http://127.0.0.1:8823`。已在运行时再点一次只会开浏览器，不会重复起进程。

逻辑在 `start_dashboard.ps1`，可以手动执行：

```bash
powershell -NoProfile -ExecutionPolicy Bypass -File start_dashboard.ps1            # 启动 + 开浏览器
powershell -NoProfile -ExecutionPolicy Bypass -File start_dashboard.ps1 -NoBrowser # 只启后端
```

后端日志在 `outputs/web_server.log`（stdout）和 `outputs/web_server.err.log`（请求日志 + 报错）。
项目挪位置后，重新建快捷方式即可（目标：`powershell.exe -NoProfile -ExecutionPolicy Bypass
-WindowStyle Hidden -File "<项目路径>\start_dashboard.ps1"`）。

## 数据层

- **来源**：中证指数官网公开接口（免费、无 token）。
- **行业池**：中证全指一级行业指数 10 个（`000986`~`000995`）。付费的申万 31 个行业指数无免费渠道，
  这里用同为“一级行业”口径的中证全指行业指数替代；换申万只需改 `config.UNIVERSE` 和 `data_loader._fetch_one()`。
- **增量策略**：只拉“库里最新日期往前 7 天 → 今天”，重复运行不会重复入库，
  往前多取 7 天用于覆盖数据修订和非交易日回填的假行。

四张表（`db.py`）：

| 表 | 用途 |
| --- | --- |
| `index_daily` | 行情，主键 `(index_code, trade_date)`，重复写入自动去重 |
| `sync_log` | 每次拉取的记录，页面上能看到“最近同步” |
| `runs` | 每次回测的参数 + 指标 |
| `run_groups` | 每次回测逐调仓日 × 分组的结果 |

## 文件结构

```
dtw_phase1/
├── config.py            参数与数据库连接
├── db.py                Postgres 读写（行情 / 同步记录 / 回测结果）
├── data_loader.py       增量拉取 + 落库 + 读宽表
├── preprocess.py        对数超额收益
├── template_builder.py  模板库（含 known_date：标签兑现日）
├── dtw_matcher.py       numpy 带宽 DTW（按模板向量化）
├── validator.py         分组验证、画图、生成报告
├── diagnostics.py       波动率假说诊断（截面 Spearman + 标准化修正对比）
├── plan_steps.py        验证计划：相似度变换 / 时间尺度矩阵 / 分位数标签+滚动库
├── run_phase1.py        命令行主入口
├── webapp.py            Flask 调试页后端
├── web_index.html       调试页（单文件，原生 JS + canvas）
├── param_scan.py        阈值 × 带宽 参数扫描
└── docker-compose.yml   Postgres 容器定义
```

## 与设计文档的两处偏差（都有原因）

1. **DTW 用 numpy 自实现，没用 fastdtw。** 本机 pip 安装被环境阻断，改为实现带 Sakoe-Chiba 带宽的精确 DTW，
   并按模板维度向量化：约束与 `fastdtw(dist=euclidean, radius=5)` 一致，只是不做多分辨率近似，更快也更精确。
2. **模板库做了 walk-forward 过滤。** 每个调仓日只使用“走强标签已兑现”的模板（`known_date < 调仓日`），
   设计文档伪代码没有这层约束，会产生前视偏差——见上面的结论与报告里的对照实验。

## 输出（工程根目录 `outputs/`）

| 文件 | 内容 |
| --- | --- |
| `validation_report.md` | 参数、模板统计、验收结论、对照实验、稳健性、参数敏感性、波动率假说诊断 |
| `vol_proxy_report.md` | 波动率假说诊断详情（截面 Spearman + 三种标准化口径修正对比） |
| `vol_proxy_correlation.csv` | 逐调仓日的距离~波动率相关系数 |
| `vol_proxy_scatter.png` | 距离 vs 波动率散点图（按日截面标准化后汇总） |
| `group_summary.csv` | 全样本 / 样本外各分组的均值、标准差、观测数 |
| `group_results.csv` | 逐调仓日 × 分组的未来一周平均超额收益 |
| `cumulative_returns.png` | 三组累计超额收益曲线 |
| `run_<id>.png` | Web 页面每次回测的累计收益图 |

## 说明

数据库连接默认 `127.0.0.1:5433`，可用环境变量覆盖：`FF_DB_HOST` / `FF_DB_PORT` /
`FF_DB_NAME` / `FF_DB_USER` / `FF_DB_PASSWORD`。
