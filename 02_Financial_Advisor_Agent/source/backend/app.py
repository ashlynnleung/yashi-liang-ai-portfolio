"""Flask backend - API"""

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import os
import sys
from backend.agents.orchestrator import AgentOrchestrator
from backend.trading.simulator import TradingSimulator
from langchain_ollama import ChatOllama
from backend.agents.base import OLLAMA_BASE_URL, DEFAULT_MODEL


# project path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from agents.orchestrator import AgentOrchestrator

app = Flask(__name__, static_folder='../frontend', static_url_path='')
CORS(app)

# initialize Agent orchestrator
llm = ChatOllama(
    model=DEFAULT_MODEL,
    base_url=OLLAMA_BASE_URL,
    temperature=0.3
)
simulator = TradingSimulator(portfolio_value=100000)
orchestrator = AgentOrchestrator(llm=llm, simulator=simulator)


@app.route('/')
def index():
    """front end"""
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/api/analyze', methods=['POST'])
def analyze():
    """
    API endpoint
    request body: {
        "ticker": "AAPL",
        "risk_tolerance": "moderate",
        "portfolio_value": 100000
    }
    """
    data = request.get_json()
    
    ticker = data.get('ticker', '').strip().upper()
    if not ticker:
        return jsonify({'error': 'please provide stock code'}), 400
    
    risk_tolerance = data.get('risk_tolerance', 'moderate')
    portfolio_value = data.get('portfolio_value', 100000)
    
    try:
        # execute multi Agent analysis
        results = orchestrator.analyze(
            ticker=ticker,
            risk_tolerance=risk_tolerance,
            portfolio_value=portfolio_value
        )
        
        # extract key info
        response = {
            'success': True,
            'ticker': ticker,
            'sentiment': {
                'score': results.get('sentiment', {}).get('sentiment_score', 0),
                'overall': results.get('sentiment', {}).get('overall_sentiment', 'neutral'),
                'summary': results.get('sentiment', {}).get('summary', '')
            },
            'technical': {
                'price': results.get('technical', {}).get('current_price', 0),
                'signal': results.get('technical', {}).get('signal', 'hold'),
                'trend': results.get('technical', {}).get('trend', 'neutral'),
                'rsi': results.get('technical', {}).get('indicators', {}).get('rsi', 0),
                'summary': results.get('technical', {}).get('summary', '')
            },
            'risk': {
                'score': results.get('risk', {}).get('risk_score', 0),
                'level': results.get('risk', {}).get('risk_level', 'medium'),
                'max_drawdown': results.get('risk', {}).get('max_drawdown', 0),
                'suggested_position': results.get('risk', {}).get('suggested_position_pct', 0),
                'summary': results.get('risk', {}).get('summary', '')
            },
            'decision': {
                'decision': results.get('decision', {}).get('decision', 'hold'),
                'confidence': results.get('decision', {}).get('confidence', 0),
                'action': results.get('decision', {}).get('action_plan', {}).get('action', ''),
                'recommendation': results.get('decision', {}).get('recommendation', ''),
                'summary': results.get('decision', {}).get('summary', '')
            },
            'trade_execution': results.get('trade_execution', {}),
            'report': results.get('report', '')
        }
        
        return jsonify(response)
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/health', methods=['GET'])
def health():
    """health check"""
    return jsonify({'status': 'ok'})


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)