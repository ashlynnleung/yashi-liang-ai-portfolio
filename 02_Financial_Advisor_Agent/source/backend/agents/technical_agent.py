"""Tenichal Agent"""

import pandas as pd
import numpy as np
from .base import BaseAgent
from backend.data_fetcher import get_data_fetcher


class TechnicalAgent(BaseAgent):
    """Technical Agent"""
    
    def __init__(self, llm=None):
        super().__init__("TechnicalAgent", llm)
        self.data_fetcher = get_data_fetcher()
    
    def analyze(self, context: dict) -> dict:
        """
        input: {'ticker': 'AAPL', 'period': '6mo', 'company_name': 'Apple Inc.'}
        output: {'current_price': float, 
               'indicators': {...}, 
               'trend': 'bullish/neutral/bearish',
               'signal': 'strong_buy/buy/hold/sell/strong_sell',
               'support_resistance': {...},
               'summary': str}
        """
        ticker = context.get('ticker', 'AAPL')
        period = context.get('period', '6mo')
        
        # Fetch historical data and flatten MultiIndex columns if present
        df = self.data_fetcher.get_stock_data(ticker, period)
        
        if df.empty:
            return {"error": f"No data available for ticker {ticker}"}

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        current_price = float(df['close'].iloc[-1])

        
        # indicators
        indicators = self._calculate_indicators(df)
        trend = self._determine_trend(indicators, current_price, df)
        signal = self._generate_signal(indicators, trend)
        support_resistance = self._find_support_resistance(df)
        
        return {
            "agent": self.name,
            "current_price": round(current_price, 2),
            "volume": int(df['volume'].iloc[-1]),
            "indicators": indicators,
            "trend": trend,
            "signal": signal,
            "support_resistance": support_resistance,
            "summary": self._generate_summary(trend, signal, indicators, current_price)
        }
    
    def _calculate_indicators(self, df: pd.DataFrame) -> dict:
        """calculate indicators"""
        close = df['close']
        
        # SMA average movement
        sma_20 = close.rolling(window=20).mean().iloc[-1]
        sma_50 = close.rolling(window=50).mean().iloc[-1]
        sma_200 = float(close.rolling(window=200).mean().iloc[-1]) if len(close) >= 200 else None
        # RSI
        rsi = self._calculate_rsi(close)
        
        # MACD
        macd, signal_line, histogram = self._calculate_macd(close)
        
        # Bollinger
        bb_upper, bb_middle, bb_lower = self._calculate_bollinger_bands(close)
        
        # ATR
        atr = self._calculate_atr(df)
        
        return {
            "sma_20": round(sma_20, 2) if pd.notna(sma_20) else None,
            "sma_50": round(sma_50, 2) if pd.notna(sma_50) else None,
            "sma_200": round(sma_200, 2) if pd.notna(sma_200) else None,
            "rsi": round(rsi, 2) if rsi else None,
            "macd": {"macd": round(macd, 4), "signal": round(signal_line, 4), 
                     "histogram": round(histogram, 4)},
            "bollinger_bands": {"upper": round(bb_upper, 2), "middle": round(bb_middle, 2), 
                               "lower": round(bb_lower, 2)},
            "atr": round(atr, 2)
        }
    
    def _calculate_rsi(self, prices: pd.Series, period: int = 14) -> float:
        """ RSI """
        delta = prices.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.rolling(window=period).mean()
        avg_loss = loss.rolling(window=period).mean()
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return rsi.iloc[-1] if not rsi.empty else 50
    
    def _calculate_macd(self, prices: pd.Series):
        """MACD"""
        exp1 = prices.ewm(span=12, adjust=False).mean()
        exp2 = prices.ewm(span=26, adjust=False).mean()
        macd = exp1 - exp2
        signal_line = macd.ewm(span=9, adjust=False).mean()
        histogram = macd - signal_line
        return macd.iloc[-1], signal_line.iloc[-1], histogram.iloc[-1]
    
    def _calculate_bollinger_bands(self, prices: pd.Series, period: int = 20, std_dev: int = 2):
        """bollinger"""
        sma = prices.rolling(window=period).mean()
        std = prices.rolling(window=period).std()
        upper = sma + (std * std_dev)
        lower = sma - (std * std_dev)
        return upper.iloc[-1], sma.iloc[-1], lower.iloc[-1]
    
    def _calculate_atr(self, df: pd.DataFrame, period: int = 14) -> float:
        """ATR"""
        high = df['high']
        low = df['low']
        close = df['close'].shift(1)
        tr1 = high - low
        tr2 = (high - close).abs()
        tr3 = (low - close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=period).mean()
        return atr.iloc[-1]
    
    def _determine_trend(self, indicators: dict, current_price: float, df: pd.DataFrame) -> str:
        """trend"""
        bullish_signals = 0
        bearish_signals = 0
        
        # price and average line
        sma_20 = indicators.get('sma_20')
        sma_50 = indicators.get('sma_50')
        if sma_20 and current_price > sma_20:
            bullish_signals += 1
        elif sma_20:
            bearish_signals += 1
        
        if sma_50 and current_price > sma_50:
            bullish_signals += 1
        elif sma_50:
            bearish_signals += 1
        
        # RSI
        rsi = indicators.get('rsi')
        if rsi:
            if rsi > 70:
                bearish_signals += 1  # overbought
            elif rsi < 30:
                bullish_signals += 1  # oversold
            elif rsi > 50:
                bullish_signals += 1
        
        # MACD
        macd = indicators.get('macd', {})
        if macd.get('histogram', 0) > 0:
            bullish_signals += 1
        else:
            bearish_signals += 1
        
        # trend
        if bullish_signals >= 3:
            return "bullish"
        elif bearish_signals >= 3:
            return "bearish"
        else:
            return "neutral"
    
    def _generate_signal(self, indicators: dict, trend: str) -> str:
        """generate signal"""
        signal_score = 0
        
        # RSI signal
        rsi = indicators.get('rsi')
        if rsi:
            if rsi < 30:
                signal_score += 2
            elif rsi < 40:
                signal_score += 1
            elif rsi > 70:
                signal_score -= 2
            elif rsi > 60:
                signal_score -= 1
        
        # MACD signal
        macd = indicators.get('macd', {})
        if macd.get('histogram', 0) > 0:
            signal_score += 1
        else:
            signal_score -= 1
        
        # trend signal
        if trend == "bullish":
            signal_score += 1
        elif trend == "bearish":
            signal_score -= 1
        
        if signal_score >= 2:
            return "strong_buy"
        elif signal_score >= 1:
            return "buy"
        elif signal_score >= -1:
            return "hold"
        elif signal_score >= -2:
            return "sell"
        else:
            return "strong_sell"
    
    def _find_support_resistance(self, df: pd.DataFrame, lookback: int = 50) -> dict:
        """find support resistance"""
        recent = df.tail(lookback)
        high = recent['high'].max()
        low = recent['low'].min()
        
        # key point
        pivot = (high + low + recent['close'].iloc[-1]) / 3
        resistance1 = 2 * pivot - low
        support1 = 2 * pivot - high
        
        return {
            "resistance": round(resistance1, 2),
            "support": round(support1, 2),
            "period_high": round(high, 2),
            "period_low": round(low, 2)
        }
    
    def _generate_summary(self, trend: str, signal: str, indicators: dict, price: float) -> str:
        """Generate a plain-English technical analysis summary."""
        rsi = indicators.get('rsi', 50)
        if rsi < 30:
            rsi_desc = f"RSI at {rsi} — oversold territory, potential rebound."
        elif rsi > 70:
            rsi_desc = f"RSI at {rsi} — overbought territory, watch for pullback."
        else:
            rsi_desc = f"RSI at {rsi} — neutral zone."

        return (
            f"Current price ${price:.2f}. Signal: {signal.replace('_', ' ').title()}. "
            f"Trend: {trend.capitalize()}. {rsi_desc}"
        )