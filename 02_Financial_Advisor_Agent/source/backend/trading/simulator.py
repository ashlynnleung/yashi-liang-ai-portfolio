"""Trading Simulator - Records simulated trades"""

import json
from datetime import datetime
import os
import sys

# Add parent directory to path for imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brokers.moomoo_broker import MooMooBroker


class TradingSimulator:
    """Simulates trade execution and records history"""
    
    def __init__(self, portfolio_value=100000):
        self.portfolio_value = portfolio_value
        self.positions = {}
        self.trade_history = []
        self.history_file = "trade_history.json"
        self._broker = MooMooBroker()  # Reuse broker logic for consistency
        self._load_history()
    
    def _load_history(self):
        """Load existing trade history from file"""
        if os.path.exists(self.history_file):
            try:
                with open(self.history_file, 'r') as f:
                    data = json.load(f)
                    self.trade_history = data.get('trades', [])
                    self.positions = data.get('positions', {})
            except:
                pass
    
    def _save_history(self):
        """Save trade history to file"""
        with open(self.history_file, 'w') as f:
            json.dump({
                'trades': self.trade_history,
                'positions': self.positions
            }, f, indent=2)
    
    def execute_trade(self, ticker: str, action: str, price: float, 
                      confidence: int, reason: str, position_pct: float = None) -> dict:
        """
        Execute a simulated trade
        
        Args:
            ticker: Stock symbol to trade
            action: buy/sell/hold
            price: Current price per share
            confidence: Decision confidence (0-100)
            reason: Trading rationale
            position_pct: Position percentage of portfolio (optional, defaults to 10%)
        """
        
        # Normalize action
        action = action.lower().replace('strong_', '')
        
        if action == 'hold':
            return {'executed': False, 'message': 'No action for HOLD'}
        
        if action in ['buy', 'sell']:
            # Convert symbol to broker format for consistency
            converted_symbol = self._broker._convert_symbol(ticker)
            
            # Calculate shares based on position percentage
            if position_pct is None:
                # Backward compatibility: use 10% if not specified
                position_pct = 10.0
            
            trade_value = self.portfolio_value * (position_pct / 100)
            raw_shares = int(trade_value / price)
            
            if raw_shares == 0:
                return {'executed': False, 'message': f'Insufficient funds for {ticker}'}
            
            # Apply HK stock board lot adjustment if needed
            shares = raw_shares
            if converted_symbol.startswith('HK.'):
                shares, lots = self._broker._adjust_hk_quantity(converted_symbol, raw_shares)
                if shares != raw_shares:
                    print(f"[Simulator] HK stock: adjusted {raw_shares} -> {shares} shares ({lots} lot(s))")
            
            trade_record = {
                'timestamp': datetime.now().isoformat(),
                'ticker': ticker,
                'converted_symbol': converted_symbol,
                'action': action.upper(),
                'shares': shares,
                'price': price,
                'trade_value': shares * price,
                'position_pct': position_pct,
                'confidence': confidence,
                'reason': reason[:200]
            }
            
            # Update portfolio value and positions
            if action == 'buy':
                self.portfolio_value -= shares * price
                self.positions[ticker] = self.positions.get(ticker, 0) + shares
            else:  # sell
                self.portfolio_value += shares * price
                current_holding = self.positions.get(ticker, 0)
                self.positions[ticker] = max(0, current_holding - shares)
            
            self.trade_history.append(trade_record)
            self._save_history()
            
            return {
                'executed': True,
                'trade': trade_record,
                'message': f'Executed {action.upper()} {shares} shares of {ticker} at ${price} (position: {position_pct}%)'
            }
        
        return {'executed': False, 'message': f'Unknown action: {action}'}
    
    def get_portfolio_summary(self) -> dict:
        """Get current portfolio status"""
        return {
            'cash': round(self.portfolio_value, 2),
            'trade_count': len(self.trade_history),
            'history_file': self.history_file
        }
    
    @property
    def trades(self):
        """Alias for trade_history"""
        return self.trade_history