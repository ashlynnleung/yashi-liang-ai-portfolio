Phase 1 的目标很明确：用最少代码验证“DTW 相似度最高的行业，未来一周超额收益确实更高”。不搭建完整回测框架，不接入实盘，不处理极端边界情况。以下设计围绕这个目标展开。

整体架构
text
数据层 → 预处理层 → 模板库层 → DTW 匹配层 → 分组验证层 → 输出报告
每一层只做一件事，层间用 pandas DataFrame 传递。总代码量控制在 300–500 行以内。

1. 数据层：获取行业日线数据
需要的数据：申万一级行业指数（或你已有的行业 ETF）的日线收盘价，覆盖至少 2018 年至今。研报回测区间为 2016–2026，但 Phase 1 用 2018 起即可，目的是验证信号方向，不是复现研报业绩。

数据获取方式（二选一）：

如果你有 Wind/Tushare/AlphaKit 等数据源，直接拉取申万一级行业指数日线。AlphaKit SDK 提供了 sw_daily() 方法可查询申万行业日线。

如果暂时没有付费数据源，用对应的行业 ETF 日线替代。ETF 数据从公开渠道（如 AkShare）即可获取，流动性好的行业 ETF 走势与行业指数高度相关。

输出：一个宽表 DataFrame，index 为交易日，columns 为各行业名称，values 为收盘价。命名为 price_df。

2. 预处理层：计算对数超额收益
步骤：

python
# 1. 计算各行业日收益率
returns_df = price_df.pct_change()

# 2. 计算行业等权基准收益
# 基准 = 所有候选行业当期收益的算术平均
benchmark_returns = returns_df.mean(axis=1)

# 3. 计算超额收益（行业收益 - 基准收益）
excess_returns_df = returns_df.sub(benchmark_returns, axis=0)

# 4. 取对数（研报明确使用对数超额收益）
# 注意：excess_returns 可能为负，取对数前需处理
# 研报的做法是对 (1 + excess_return) 取对数，等价于对数收益率
log_excess_df = np.log(1 + excess_returns_df)
关键细节：基准用行业等权，不是沪深 300。研报的超额收益定义就是策略收益减去行业等权收益。对数处理使涨跌权重对称、压缩极端值干扰，让 DTW 专注于涨跌节奏而非幅度。

输出：log_excess_df，与 price_df 同形状。

3. 模板库层：构建“走强前夕”的历史片段
这是 Phase 1 最需要你调试参数的地方，研报没有公开精确数值。

起始参数建议（基于常识设定，需在验证中调整）：

python
TEMPLATE_LENGTH = 20        # 模板序列长度（交易日）
FUTURE_WINDOW = 5           # “走强”判定窗口
STRONG_THRESHOLD = 0.02     # 未来5日累计超额收益 > 2% 视为走强
模板提取逻辑：

python
templates = []  # 存储模板序列

for industry in log_excess_df.columns:
    series = log_excess_df[industry].dropna()
    for t in range(TEMPLATE_LENGTH, len(series) - FUTURE_WINDOW):
        # 计算未来 FUTURE_WINDOW 日的累计超额收益
        future_sum = series.iloc[t : t + FUTURE_WINDOW].sum()
        if future_sum > STRONG_THRESHOLD:
            # 截取走强前 TEMPLATE_LENGTH 日的序列作为模板
            template = series.iloc[t - TEMPLATE_LENGTH : t].values
            templates.append({
                'industry': industry,
                'end_date': series.index[t],
                'sequence': template
            })
你需要调试的：

STRONG_THRESHOLD 太小 → 模板过多，噪声大；太大 → 模板太少，匹配不到。

TEMPLATE_LENGTH 太短 → 捕捉不到结构；太长 → 匹配灵活性下降。

建议先跑一遍看看每个行业能产生多少个模板。如果某个行业模板数 < 10，说明阈值太严。

输出：templates 列表，每个元素包含行业名、模板结束日期、模板序列（numpy array）。

4. DTW 匹配层：计算当前行业与模板的距离
工具选择：用 fastdtw，比标准 DTW 快一个数量级，精度损失在 Phase 1 可接受。

python
from fastdtw import fastdtw
from scipy.spatial.distance import euclidean

def compute_dtw_distance(current_seq, template_seq, radius=5):
    """
    current_seq: 当前行业的 TEMPLATE_LENGTH 日对数超额收益序列
    template_seq: 模板序列
    radius: Sakoe-Chiba 带宽约束，限制弯曲程度
    """
    distance, _ = fastdtw(current_seq, template_seq, 
                          dist=euclidean, radius=radius)
    return distance
带宽参数 radius 的含义：fastdtw 的 radius 控制搜索窗口大小。radius 越小越快但可能错过最优对齐；radius 越大越慢但更精确。Phase 1 建议从 5 起步（序列长度 20 的 25%），调试范围 3–8。

每个调仓日的匹配流程：

python
def get_dtw_scores(log_excess_df, templates, rebalance_date, template_length):
    """
    对每个行业，计算其当前序列与所有模板的最小 DTW 距离。
    返回：Series，index=行业名，values=最小DTW距离
    """
    scores = {}
    
    for industry in log_excess_df.columns:
        series = log_excess_df[industry].dropna()
        
        # 确保 rebalance_date 之前有足够数据
        if rebalance_date not in series.index:
            continue
        
        # 取当前行业在调仓日之前的 template_length 日序列
        idx = series.index.get_loc(rebalance_date)
        if idx < template_length:
            continue
        current_seq = series.iloc[idx - template_length : idx].values
        
        # 与所有模板计算 DTW 距离，取最小值
        min_dist = float('inf')
        for tmpl in templates:
            dist = compute_dtw_distance(current_seq, tmpl['sequence'])
            if dist < min_dist:
                min_dist = dist
        
        scores[industry] = min_dist
    
    return pd.Series(scores)
计算量估算：假设 30 个行业 × 每周 1 个调仓日 × 250 周（5 年） × 每个行业平均 50 个模板 = 约 37.5 万次 DTW 计算。fastdtw 在序列长度 20、radius=5 时每次计算约 0.1ms，总耗时约 40 秒。可接受，不需要并行化。

5. 分组验证层：核心验收逻辑
调仓日生成：固定周频，取每周最后一个交易日。

python
# 生成周频调仓日列表
weekly_dates = log_excess_df.index.to_series().resample('W-FRI').last().dropna()
分组逻辑：每个调仓日，将所有行业按 DTW 距离从小到大排序（距离越小越相似），分为 3 组。

python
def validate_signal(log_excess_df, templates, weekly_dates, template_length, n_groups=3):
    """
    返回：每个调仓日、每个分组的未来一周平均超额收益
    """
    results = []
    
    for i, rebalance_date in enumerate(weekly_dates[:-1]):
        scores = get_dtw_scores(log_excess_df, templates, rebalance_date, template_length)
        
        if len(scores) < n_groups:
            continue
        
        # 按 DTW 距离从小到大排序，分组
        ranked = scores.sort_values()  # 距离小 = 最相似
        groups = np.array_split(ranked.index, n_groups)
        
        # 计算未来一周（到下一个调仓日）各组的实际超额收益
        next_date = weekly_dates[i + 1]
        
        for g_idx, group_industries in enumerate(groups):
            group_returns = []
            for industry in group_industries:
                future_ret = log_excess_df[industry].loc[
                    (log_excess_df.index > rebalance_date) & 
                    (log_excess_df.index <= next_date)
                ].sum()
                group_returns.append(future_ret)
            
            results.append({
                'rebalance_date': rebalance_date,
                'group': g_idx,  # 0=最相似, 1=中间, 2=最不相似
                'group_return': np.mean(group_returns)
            })
    
    return pd.DataFrame(results)
分组含义：

Group 0：DTW 距离最小的行业（与“走强前夕”形态最相似）

Group 2：DTW 距离最大的行业

6. 输出报告：验收指标
核心验收指标（对应你之前设定的 Phase 1 目标）：

python
# 汇总统计
summary = results.groupby('group')['group_return'].agg(['mean', 'std', 'count'])

# 验收标准 1：Group 0 的周度平均超额收益 > 0
group0_mean = summary.loc[0, 'mean']

# 验收标准 2：Group 0 与 Group 2 的差值 > 0.5 个百分点/周
diff = summary.loc[0, 'mean'] - summary.loc[2, 'mean']

# 验收标准 3：样本外验证（2024-2026）
out_of_sample = results[results['rebalance_date'] >= '2024-01-01']
oos_summary = out_of_sample.groupby('group')['group_return'].mean()
输出文件：

group_summary.csv：全样本和样本外各分组的周度平均超额收益、标准差、观测数

cumulative_returns.png：Group 0、Group 1、Group 2 的累计超额收益曲线对比

validation_report.md：文字结论，包括是否通过验收标准、参数配置记录、异常发现

累计收益曲线绘制：

python
import matplotlib.pyplot as plt

pivot = results.pivot(index='rebalance_date', columns='group', values='group_return')
cumulative = pivot.fillna(0).cumsum()

plt.figure(figsize=(12, 6))
for g in [0, 1, 2]:
    label = ['最相似 (Group 0)', '中间 (Group 1)', '最不相似 (Group 2)'][g]
    plt.plot(cumulative.index, cumulative[g], label=label)
plt.legend()
plt.title('DTW 分组累计超额收益')
plt.savefig('cumulative_returns.png')
7. 项目文件结构
text
dtw_phase1/
├── config.py              # 所有参数集中管理
├── data_loader.py         # 数据获取与缓存
├── preprocess.py          # 对数超额收益计算
├── template_builder.py    # 模板库构建
├── dtw_matcher.py         # DTW 距离计算
├── validator.py           # 分组验证与输出
└── run_phase1.py          # 主入口
config.py 内容：

python
# 数据
START_DATE = '2018-01-01'
END_DATE = '2026-12-10'

# 模板
TEMPLATE_LENGTH = 20
FUTURE_WINDOW = 5
STRONG_THRESHOLD = 0.02

# DTW
DTW_RADIUS = 5

# 验证
N_GROUPS = 3
OOS_START = '2024-01-01'
8. 需要你提前准备的
数据源：确认你能获取申万一级行业指数或对应 ETF 的日线数据。如果暂时没有，先用 AkShare 的行业 ETF 数据跑通流程。

运行环境：pip install fastdtw pandas numpy matplotlib scipy。

预期时间：数据准备 0.5 天，编码 1–2 天，参数调试与验证 1–2 天。总计 3–5 天可完成 Phase 1。

Phase 1 不做什么：不处理停牌/缺失数据的复杂填充、不做交易成本模拟、不接入模拟盘、不优化参数到“最优”。这些是 Phase 2 的事。Phase 1 只回答一个问题：DTW 距离最小的那组行业，未来一周的超额收益是否真的更高。 如果答案是否定的，后面的工作都没有意义。