Financial Advisor Agent - README_EN

🔧 Installation
1. Clone Repository
git clone <repository-url>
cd financial-advisor-agent
2. Install Dependencies
pip install -r requirements.txt
3. Configure Environment
ALPHAVANTAGE_API_KEY=your_alpha_vantage_key
FINNHUB_API_KEY=your_finnhub_key
OLLAMA_BASE_URL=http://localhost:11434
DEFAULT_MODEL=qwen2.5:7b
4. Start Ollama
ollama pull qwen2.5:7b
ollama serve
5. Run Application
python run.py
6. Start Moomoo for trading
7. Visit http://localhost:5000

📋 Overview
Financial Advisor Agent is an intelligent multi-agent trading system that integrates sentiment analysis, technical analysis, risk assessment, and LLM-powered decision making. The system supports both US and Hong Kong stock markets with real-time data fetching and simulated/real trading execution via MooMoo broker.

🏗️ System Architecture
financial-advisor-agent/
├── backend/
│   ├── agents/              # Multi-Agent modules
│   │   ├── sentiment_agent.py   # Market sentiment analysis
│   │   ├── technical_agent.py   # Technical indicators
│   │   ├── risk_agent.py        # Risk assessment
│   │   ├── decision_agent.py    # LLM autonomous decision
│   │   └── orchestrator.py      # Agent coordinator
│   ├── brokers/             # Broker API wrappers
│   │   └── moomoo_broker.py     # MooMoo integration
│   ├── trading/             # Trading simulation
│   │   └── simulator.py         # Trade recorder
│   ├── config.py            # API configuration
│   ├── config_manager.py    # HK lot size manager
│   ├── data_fetcher.py      # Multi-source data fetching
│   ├── app.py               # Flask web server
│   └── hk_lot_sizes.json    # HK stock lot sizes
├── templates/
│   └── index.html           # Frontend dashboard
├── .env                     # Environment variables
├── requirements.txt         # Dependencies
└── run.py                   # Entry point

🤖 Agents
Agent	        Function	                                        Data Source
SentimentAgent	News sentiment analysis	                                Alpha Vantage / Finnhub
TechnicalAgent	Technical indicators (RSI, MACD, Bollinger, etc.)	yfinance / Alpha Vantage
RiskAgent	Risk metrics (VaR, Drawdown, Beta, Sharpe)	        yfinance / Alpha Vantage
DecisionAgent	LLM-powered trading decision	                        Ollama (Qwen2.5)

📊 Data Flow
User Input → Flask API → Orchestrator
                           ├→ SentimentAgent (news + LLM)
                           ├→ TechnicalAgent (indicators)
                           ├→ RiskAgent (risk metrics)
                           └→ DecisionAgent (LLM decision)
                                    ↓
                              Trade Execution
                           (MooMoo Broker / Simulator)


Financial Advisor Agent - 使用指南_中文
📋 概述
Financial Advisor Agent 是一个智能多代理交易系统，集成了情绪分析、技术分析、风险评估和基于大语言模型的决策能力。系统支持美股和港股市场，通过 MooMoo 券商实现实时数据获取和模拟/实盘交易执行。
🏗️ 系统架构
financial-advisor-agent/
├── backend/
│   ├── agents/              # 多代理模块
│   │   ├── sentiment_agent.py   # 市场情绪分析
│   │   ├── technical_agent.py   # 技术指标
│   │   ├── risk_agent.py        # 风险评估
│   │   ├── decision_agent.py    # LLM自主决策
│   │   └── orchestrator.py      # 代理协调器
│   ├── brokers/             # 券商接口封装
│   │   └── moomoo_broker.py     # MooMoo集成
│   ├── trading/             # 交易模拟
│   │   └── simulator.py         # 交易记录
│   ├── config.py            # API配置
│   ├── config_manager.py    # 港股手数管理
│   ├── data_fetcher.py      # 多源数据获取
│   ├── app.py               # Flask Web服务
│   └── hk_lot_sizes.json    # 港股每手股数
├── templates/
│   └── index.html           # 前端界面
├── .env                     # 环境变量
├── requirements.txt         # 依赖包
└── run.py                   # 启动入口

🤖 代理模块
代理	       功能	                             数据源
情绪分析代理	新闻情绪分析	                       Alpha Vantage / Finnhub
技术分析代理	技术指标（RSI、MACD、布林带等） 	yfinance / Alpha Vantage
风险评估代理	风险指标（VaR、回撤、Beta、夏普）	yfinance / Alpha Vantage
决策代理	基于LLM的交易决策	               Ollama (Qwen2.5)

📊 数据流
用户输入 → Flask API → 协调器
                          ├→ 情绪分析代理（新闻 + LLM）
                          ├→ 技术分析代理（指标计算）
                          ├→ 风险评估代理（风险指标）
                          └→ 决策代理（LLM决策）
                                   ↓
                              交易执行
                          （MooMoo券商/模拟器）

🔧 安装
1. 克隆仓库并cd到解压的文件夹下
git clone <repository-url>
cd financial-advisor-agent
2. 安装依赖
pip install -r requirements.txt
3. 配置环境变量
ALPHAVANTAGE_API_KEY=your_alpha_vantage_key
FINNHUB_API_KEY=your_finnhub_key
OLLAMA_BASE_URL=http://localhost:11434
DEFAULT_MODEL=qwen2.5:7b
4. 启动 Ollama 并拉取适用模型
ollama pull qwen2.5:7b
ollama serve
5. 运行应用
python run.py
6. 启动 Moomoo 进行交易
7. 访问 http://localhost:5000


【版本变更历史】
Update：
        当前版本 V1.1：调整适配港股整手交易；sentiment analysis增加Finnhub接口；
History
        历史版本V1.0：支持4个agent基础协同及前端展示

