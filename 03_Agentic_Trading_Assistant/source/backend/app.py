# backend/app.py
from flask import Flask, request, jsonify
from flask_cors import CORS
import asyncio
import sys
import os
import yfinance as yf
from datetime import datetime

# 添加项目根目录到路径
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

app = Flask(__name__)
CORS(app)

# 全局智能体实例
orchestrator = None

def init_agents():
    """初始化你的智能体系统"""
    global orchestrator
    try:
        # TODO: 导入你的智能体代码
        # from core.orchestrator import Orchestrator
        # 
        # config = {
        #     "sentiment": {"model": "ProsusAI/finbert"},
        #     "technical": {"model_path": None},
        #     "risk": {"capital": 100000},
        #     "execution": {}
        # }
        # orchestrator = Orchestrator(config)
        # print("✓ 智能体初始化成功")
        
        print("⚠️ Mock mode（等待集成你的智能体）")
        orchestrator = None
    except Exception as e:
        print(f"✗ 智能体初始化失败: {e}")
        orchestrator = None

@app.route('/api/analyze', methods=['POST'])
def analyze():
    """
    智能体分析接口
    返回分析结果供前端 SimulatedBroker 决策
    """
    data = request.json
    symbol = data.get('symbol', 'AAPL').upper()
    price = data.get('price', 0)
    
    # 如果没传价格，获取实时价格
    if price == 0:
        price = get_realtime_price(symbol)
    
    # 获取技术指标数据（供智能体分析）
    technical_data = get_technical_indicators(symbol)
    
    # 调用你的智能体逻辑
    if orchestrator:
        try:
            result = run_analysis(symbol, price, technical_data)
            return jsonify(result)
        except Exception as e:
            return jsonify({
                "success": False,
                "error": str(e)
            }), 500
    
    # 模拟分析结果（等待你的智能体代码）
    return jsonify({
        "success": True,
        "symbol": symbol,
        "price": price,
        "signal": "BUY",           # BUY / SELL / HOLD
        "confidence": 0.85,        # 0-1
        "reasoning": f"基于{symbol}的技术面分析，RSI处于超卖区域，MACD出现金叉信号，建议买入",
        "suggested_quantity": calculate_suggested_quantity(100000, price, 0.85),
        "stop_loss": price * 0.95,   # 5%止损
        "take_profit": price * 1.15, # 15%止盈
        "agents": {
            "sentiment": {
                "signal": "BUY",
                "confidence": 0.82,
                "metrics": {"sentiment_score": 0.45, "news_positive_ratio": 0.68}
            },
            "technical": {
                "signal": "BUY",
                "confidence": 0.91,
                "metrics": {"rsi": 32.5, "macd": 0.23, "ma_cross": "golden", "volume_ratio": 1.2}
            },
            "risk": {
                "signal": "HOLD",
                "confidence": 0.78,
                "metrics": {"var_95": 0.021, "risk_score": 0.35, "max_drawdown": 0.12}
            },
            "execution": {
                "signal": "BUY",
                "confidence": 0.88,
                "metrics": {"liquidity_score": 0.92, "estimated_slippage": 0.0005}
            }
        }
    })

@app.route('/api/market-data/quote', methods=['GET'])
def get_quote():
    """获取实时报价（供前端调用）"""
    symbol = request.args.get('symbol', 'AAPL').upper()
    price = get_realtime_price(symbol)
    
    return jsonify({
        "success": True,
        "symbol": symbol,
        "price": price,
        "change": 0.5,
        "change_percent": 0.28,
        "volume": 1234567,
        "timestamp": datetime.now().isoformat()
    })

@app.route('/api/market-data/indicators', methods=['GET'])
def get_indicators():
    """获取技术指标（供前端展示）"""
    symbol = request.args.get('symbol', 'AAPL').upper()
    data = get_technical_indicators(symbol)
    
    return jsonify({
        "success": True,
        "symbol": symbol,
        "indicators": data
    })

@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({
        "status": "ok",
        "agents_ready": orchestrator is not None,
        "timestamp": datetime.now().isoformat()
    })

def get_realtime_price(symbol):
    """获取实时价格"""
    try:
        ticker = yf.Ticker(symbol)
        data = ticker.history(period="1d")
        if not data.empty:
            return float(data['Close'].iloc[-1])
    except Exception as e:
        print(f"Fail to get price: {e}")
    return 150.0

def get_technical_indicators(symbol):
    """获取技术指标数据"""
    try:
        ticker = yf.Ticker(symbol)
        data = ticker.history(period="1mo")
        
        if data.empty:
            return {}
        
        # 计算简单指标
        close_prices = data['Close']
        rsi = calculate_rsi(close_prices)
        sma_20 = close_prices.rolling(20).mean().iloc[-1] if len(close_prices) >= 20 else close_prices.mean()
        sma_50 = close_prices.rolling(50).mean().iloc[-1] if len(close_prices) >= 50 else close_prices.mean()
        
        return {
            "current_price": float(close_prices.iloc[-1]),
            "rsi": float(rsi.iloc[-1]) if not rsi.empty else 50,
            "sma_20": float(sma_20),
            "sma_50": float(sma_50),
            "volume": int(data['Volume'].iloc[-1]),
            "high_52week": float(data['High'].max()),
            "low_52week": float(data['Low'].min())
        }
    except Exception as e:
        print(f"Fail to get Technical index: {e}")
        return {}

def calculate_rsi(prices, period=14):
    """计算RSI"""
    delta = prices.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    return rsi

def calculate_suggested_quantity(balance, price, confidence):
    """根据风险和置信度计算建议数量"""
    # 单笔交易最大风险 5% 的仓位
    risk_amount = balance * 0.05
    suggested = int(risk_amount / price)
    # 调整置信度影响
    suggested = int(suggested * (0.5 + confidence * 0.5))
    return max(1, min(suggested, 100))  # 最多100股

def run_analysis(symbol, price, technical_data):
    """运行智能体分析（集成你的代码）"""
    # 这里调用你的智能体逻辑
    # 返回格式：
    return {
        "success": True,
        "symbol": symbol,
        "price": price,
        "signal": "BUY",
        "confidence": 0.85,
        "reasoning": f"Analysis Result",
        "suggested_quantity": 10,
        "stop_loss": price * 0.95,
        "take_profit": price * 1.15,
        "agents": {}
    }

if __name__ == '__main__':
    init_agents()
    print("=" * 60)
    print("🚀 AI投顾Python后端启动中...")
    print("=" * 60)
    print("📡 API地址: http://localhost:8000")
    print("\navailable API:")
    print("  POST /api/analyze              - Agent analysis")
    print("  GET  /api/market-data/quote    - Real-time quote")
    print("  GET  /api/market-data/indicators - Technical index")
    print("  GET  /api/health               - Health check")
    print("=" * 60)
    app.run(host='0.0.0.0', port=8000, debug=True)