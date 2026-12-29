"""Risk Agent"""

import pandas as pd
import numpy as np
from .base import BaseAgent
from backend.data_fetcher import get_data_fetcher


class RiskAgent(BaseAgent):
    """Risk Agent"""
    
    def __init__(self, llm=None):
        super().__init__("RiskAgent", llm)
        self.risk_tolerance_map = {
            "conservative": {"max_position_pct": 0.15, "max_drawdown": 0.05, "var_confidence": 0.95},
            "moderate": {"max_position_pct": 0.25, "max_drawdown": 0.10, "var_confidence": 0.95},
            "aggressive": {"max_position_pct": 0.40, "max_drawdown": 0.20, "var_confidence": 0.99}
        }
        self.data_fetcher = get_data_fetcher()
    
    def analyze(self, context: dict) -> dict:
        """
        input: {'ticker': 'AAPL', 'risk_tolerance': 'moderate', 
               'portfolio_value': 100000, 'current_position': {...}}
        output: {'risk_score': float, 'risk_level': 'low/medium/high',
               'var': float, 'max_drawdown': float, 'beta': float,
               'sharpe_ratio': float, 'suggested_position_pct': float,
               'stop_loss': float, 'warnings': [...], 'summary': str}
        """
        ticker = context.get('ticker', 'AAPL')
        risk_tolerance = context.get('risk_tolerance', 'moderate')
        portfolio_value = context.get('portfolio_value', 100000)
        current_position = context.get('current_position', {})
        period = context.get('period', '1y')
        
        # Fetch historical data and flatten MultiIndex columns if present
        df = self.data_fetcher.get_stock_data(ticker, period)
        
        if df.empty:
            return {"error": f"No data available for ticker {ticker}"}

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        
        # Calculate returns and risk indicators
        returns = df['close'].pct_change().dropna()
        
        var_95 = self._calculate_var(returns, confidence=0.95)
        var_99 = self._calculate_var(returns, confidence=0.99)
        
        # MDD
        cumulative = (1 + returns).cumprod()
        running_max = cumulative.expanding().max()
        drawdown = (cumulative - running_max) / running_max
        max_drawdown = drawdown.min()
        
        # Beta （compared with spy 500）
        benchmark_df = self.data_fetcher.get_stock_data('SPX', period)
        benchmark_df.columns = [col.lower() for col in benchmark_df.columns]
        benchmark = benchmark_df['close'].pct_change().dropna()
        beta = self._calculate_beta(returns, benchmark)
        
        # Sharp ratio
        sharpe = self._calculate_sharpe_ratio(returns)
        
        # Volatility
        volatility = returns.std() * np.sqrt(252)
        
        # Comprehensive Risk Score
        risk_score = self._calculate_risk_score(var_95, max_drawdown, beta, volatility)
        
        # Determine risk level
        if risk_score <= 30:
            risk_level = "low"
        elif risk_score <= 60:
            risk_level = "medium"
        else:
            risk_level = "high"
        
        # Calculate the recommended position based on risk tolerance
        risk_config = self.risk_tolerance_map.get(risk_tolerance, self.risk_tolerance_map['moderate'])
        base_position = risk_config['max_position_pct']
        # Adjusted according to risk score
        adjusted_position = base_position * (1 - risk_score / 100)
        
        # Stop-loss price
        current_price = df['close'].iloc[-1]
        stop_loss = current_price * (1 - risk_config['max_drawdown'])
        
        # Risk Warning
        warnings = self._generate_warnings(risk_level, max_drawdown, volatility, returns)
        
        return {
            "agent": self.name,
            "risk_score": round(risk_score, 2),
            "risk_level": risk_level,
            "var_95": round(var_95 * 100, 2),
            "var_99": round(var_99 * 100, 2),
            "max_drawdown": round(max_drawdown * 100, 2),
            "beta": round(beta, 2),
            "sharpe_ratio": round(sharpe, 2),
            "volatility": round(volatility * 100, 2),
            "suggested_position_pct": round(adjusted_position * 100, 2),
            "stop_loss": round(stop_loss, 2),
            "warnings": warnings,
            "summary": self._generate_summary(risk_level, risk_score, max_drawdown, adjusted_position)
        }
    
    def _calculate_var(self, returns: pd.Series, confidence: float = 0.95) -> float:
        """VaR"""
        return returns.quantile(1 - confidence)
    
    def _calculate_beta(self, stock_returns: pd.Series, market_returns: pd.Series) -> float:
        """Beta"""
        # Align the dates of two sequences
        aligned = pd.DataFrame({'stock': stock_returns, 'market': market_returns}).dropna()
        if len(aligned) < 2:
            return 1.0
        covariance = aligned['stock'].cov(aligned['market'])
        market_var = aligned['market'].var()
        return covariance / market_var if market_var != 0 else 1.0
    
    def _calculate_sharpe_ratio(self, returns: pd.Series, risk_free_rate: float = 0.02) -> float:
        """Calculate the Sharpe Ratio (annualized）"""
        if len(returns) < 2:
            return 0
        excess_returns = returns.mean() * 252 - risk_free_rate
        volatility = returns.std() * np.sqrt(252)
        return excess_returns / volatility if volatility != 0 else 0
    
    def _calculate_risk_score(self, var: float, max_drawdown: float, beta: float, volatility: float) -> float:
        """Calculate the comprehensive risk score（0-100）"""
        # Map each indicator to a score of 0-100
        var_score = min(100, abs(var) * 2000)  # -0.05 VaR -> 100分
        dd_score = min(100, abs(max_drawdown) * 200)  # -0.20 -> 40分
        beta_score = min(100, max(0, (beta - 0.5) * 50))  # 1.5 -> 50分
        vol_score = min(100, volatility * 200)  # 0.30 -> 60分
        
        weights = {'var': 0.3, 'drawdown': 0.3, 'beta': 0.2, 'volatility': 0.2}
        score = (var_score * weights['var'] + dd_score * weights['drawdown'] + 
                 beta_score * weights['beta'] + vol_score * weights['volatility'])
        return min(100, max(0, score))
    
    def _generate_warnings(self, risk_level: str, max_drawdown: float, 
                           volatility: float, returns: pd.Series) -> list:
        """Generate Risk Warning"""
        warnings = []
        
        if risk_level == "high":
            warnings.append("⚠️ High-risk assets, it is recommended to control positions")
        
        if abs(max_drawdown) > 0.20:
            warnings.append("⚠️ The largest historical drawdown exceeds 20%, please pay attention to risk management")
        
        if volatility > 0.40:
            warnings.append("⚠️ Annualized volatility is too high (>40%), with drastic price fluctuations")
        
        # Check the proportion of negative return days
        negative_days = (returns < 0).sum() / len(returns) if len(returns) > 0 else 0.5
        if negative_days > 0.55:
            warnings.append("⚠️ In the past year, the proportion of days with declines exceeded 55%, indicating a weak trend")
        
        if not warnings:
            warnings.append("✓ The current risk level is within an acceptable range")
        
        return warnings
    
    def _generate_summary(self, risk_level: str, risk_score: float, 
                          max_drawdown: float, position_pct: float) -> str:
        """Generate a risk analysis summary"""
        risk_map = {'low': 'Low', 'medium': 'Medium', 'high': 'High'}
        return (f"Comprehensive Risk Score{risk_score}，Risk level{risk_map.get(risk_level, 'Medium')}。"
                f"Recommended Position{position_pct}%。Maximum drawdown{abs(max_drawdown):.1f}%。")