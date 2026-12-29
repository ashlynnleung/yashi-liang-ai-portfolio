"""Phase 1 全部参数集中管理。"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)  # 工作区根目录
# 注：当前环境下在本目录内新建子目录被系统权限拒绝，故输出放在工程根目录。
OUTPUT_DIR = os.path.join(PROJECT_ROOT, "outputs")

# ---------- 数据 ----------
START_DATE = "2018-01-01"
END_DATE = None          # None = 拉到今天；指定日期则用作数据截止日

# 数据库（Docker 容器 familyfinance-pg，见 docker-compose.yml）
DB = {
    "host": os.getenv("FF_DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("FF_DB_PORT", "5433")),
    "dbname": os.getenv("FF_DB_NAME", "familyfinance"),
    "user": os.getenv("FF_DB_USER", "familyfinance"),
    "password": os.getenv("FF_DB_PASSWORD", "familyfinance_dev"),
}

# Web 调试页
WEB_HOST = "127.0.0.1"
WEB_PORT = 8823

# 行业池：中证全指一级行业指数（免费数据源：中证指数官网）
# 备注：付费的申万一级行业指数（31 个）暂不可得，用中证全指一级行业指数（10 个）替代。
# 两者都是“一级行业”口径，走势高度相关；换成申万时只需改这里和 data_loader 的取数函数。
UNIVERSE = {
    "000986": "能源",
    "000987": "材料",
    "000988": "工业",
    "000989": "可选消费",
    "000990": "主要消费",
    "000991": "医药卫生",
    "000992": "金融地产",
    "000993": "信息技术",
    "000994": "通信服务",
    "000995": "公用事业",
}

# ---------- 模板 ----------
TEMPLATE_LENGTH = 20     # 模板序列长度（交易日）
FUTURE_WINDOW = 5        # “走强”判定窗口
STRONG_THRESHOLD = 0.02  # 未来 5 日累计对数超额收益 > 2% 视为走强

# ---------- DTW ----------
DTW_RADIUS = 5           # Sakoe-Chiba 带宽

# ---------- 诊断 ----------
VOL_WINDOW = 20          # 已实现波动率窗口（交易日）
VOL_NORM_WINDOW = 60     # 波动率标准化用的滚动标准差窗口

# ---------- 验证 ----------
N_GROUPS = 3
OOS_START = "2024-01-01"  # 样本外起点

# 模板数低于该值时提示阈值可能过严（对应设计文档“模板数 < 10 说明阈值太严”）
MIN_TEMPLATES_PER_INDUSTRY = 10
