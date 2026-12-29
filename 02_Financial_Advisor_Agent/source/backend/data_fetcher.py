"""data source"""

import time
import pandas as pd
import numpy as np
from typing import Optional, Dict, Any, Tuple
from functools import wraps
from datetime import datetime, timedelta

from backend.config import AlphaVantageConfig, DataSourceConfig


class DataFetcher:
    """data fetch with caching"""
    
    def __init__(self, cache_ttl: int = 300):
        """
        Initialize DataFetcher
        
        Args:
            cache_ttl: Cache time-to-live in seconds (default 5 minutes)
        """
        self.source_stats = {
            'yfinance': {'success': 0, 'fail': 0},
            'alpha_vantage': {'success': 0, 'fail': 0},
            'mock': {'success': 0, 'fail': 0}
        }
        self._last_request_time = 0
        self._cache: Dict[Tuple[str, str], Tuple[pd.DataFrame, float]] = {}
        self.cache_ttl = cache_ttl
        self._cache_hits = 0
        self._cache_misses = 0
    
    def _rate_limit(self):
        """Alpha Vantage rate limiting"""
        now = time.time()
        elapsed = now - self._last_request_time
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)
        self._last_request_time = time.time()
    
    def _get_cache_key(self, ticker: str, period: str) -> Tuple[str, str]:
        """Generate cache key from ticker and period"""
        return (ticker.upper().strip(), period)
    
    def _is_cache_valid(self, timestamp: float) -> bool:
        """Check if cached data is still valid"""
        return (time.time() - timestamp) < self.cache_ttl
    
    def _clear_expired_cache(self):
        """Remove expired cache entries"""
        current_time = time.time()
        expired_keys = [
            key for key, (_, timestamp) in self._cache.items()
            if not self._is_cache_valid(timestamp)
        ]
        for key in expired_keys:
            del self._cache[key]
    
    def clear_cache(self, ticker: str = None, period: str = None):
        """
        Clear cache for specific or all entries
        
        Args:
            ticker: Specific ticker to clear (None for all)
            period: Specific period to clear (None for all periods of ticker)
        """
        if ticker is None:
            self._cache.clear()
            print("[Cache] Cleared all cache")
            return
        
        ticker = ticker.upper().strip()
        if period is None:
            # Clear all periods for this ticker
            keys_to_remove = [key for key in self._cache.keys() if key[0] == ticker]
            for key in keys_to_remove:
                del self._cache[key]
            print(f"[Cache] Cleared cache for {ticker}")
        else:
            # Clear specific ticker + period
            cache_key = self._get_cache_key(ticker, period)
            if cache_key in self._cache:
                del self._cache[cache_key]
                print(f"[Cache] Cleared cache for {ticker} ({period})")
    
    def get_cache_stats(self) -> Dict:
        """Get cache performance statistics"""
        return {
            'cache_size': len(self._cache),
            'cache_hits': self._cache_hits,
            'cache_misses': self._cache_misses,
            'hit_rate': round(self._cache_hits / (self._cache_hits + self._cache_misses) * 100, 2) if (self._cache_hits + self._cache_misses) > 0 else 0,
            'cache_ttl_seconds': self.cache_ttl
        }
    
    def get_stock_data(self, ticker: str, period: str = '6mo', use_cache: bool = True, force_refresh: bool = False, min_period: str = None) -> Optional[pd.DataFrame]:
        """
        stock history data with caching
        
        Args:
            ticker: stock code，如 'AAPL'
            period: data period，如 '1mo', '6mo', '1y'
            use_cache: Whether to use cached data (default True)
            force_refresh: Force refresh from source even if cache exists (default False)
            min_period: If specified and cached data has longer period, use it (optional)
        Returns:
            DataFrame includes OHLCV data，return None if fails
        """

        if min_period:
            # Check if we have cached data with longer period
            longer_periods = self._get_longer_periods(period)
            for p in longer_periods:
                cache_key = self._get_cache_key(ticker, p)
                if cache_key in self._cache:
                    data, timestamp = self._cache[cache_key]
                    if self._is_cache_valid(timestamp):
                        # Filter to requested period
                        return self._filter_by_period(data.copy(), period)

        # Check cache first (unless force refresh requested)
        cache_key = self._get_cache_key(ticker, period)
        
        if use_cache and not force_refresh and cache_key in self._cache:
            data, timestamp = self._cache[cache_key]
            if self._is_cache_valid(timestamp):
                self._cache_hits += 1
                print(f"[Cache] HIT - Returning cached data for {ticker} ({period})")
                return data.copy()  # Return copy to prevent modification of cached data
            else:
                # Cache expired, remove it
                del self._cache[cache_key]
        
        self._cache_misses += 1
        print(f"[Cache] MISS - Fetching fresh data for {ticker} ({period})")
        
        # Fetch from source
        data = self._fetch_with_failover(ticker, period)
        
        # Cache the result if successful
        if data is not None and not data.empty and use_cache:
            self._cache[cache_key] = (data.copy(), time.time())
            self._clear_expired_cache()  # Clean up expired entries
        
        return data
    
    def _get_longer_periods(self, period: str) -> list:
        """Get list of periods longer than the given period"""
        period_order = ['1mo', '3mo', '6mo', '1y', '2y', '5y']
        try:
            idx = period_order.index(period)
            return period_order[idx + 1:]  # Return all periods after current
        except ValueError:
            return []
    
    def _fetch_with_failover(self, ticker: str, period: str) -> Optional[pd.DataFrame]:
        """
        Fetch data with failover chain (no caching)
        
        Args:
            ticker: stock code
            period: data period
            
        Returns:
            DataFrame with OHLCV data
        """
        # try main (yfinance)
        data = self._fetch_from_yfinance(ticker, period)
        if data is not None and not data.empty:
            self.source_stats['yfinance']['success'] += 1
            return data
        
        # try spare (Alpha Vantage)
        data = self._fetch_from_alpha_vantage(ticker, period)
        if data is not None and not data.empty:
            self.source_stats['alpha_vantage']['success'] += 1
            return data
        
        # use mock
        data = self._generate_mock_data(ticker, period)
        self.source_stats['mock']['success'] += 1
        return data
    
    def get_stock_data_batch(self, tickers: list, period: str = '6mo', use_cache: bool = True) -> Dict[str, Optional[pd.DataFrame]]:
        """
        Fetch data for multiple tickers efficiently
        
        Args:
            tickers: List of stock codes
            period: data period
            use_cache: Whether to use cached data
            
        Returns:
            Dictionary mapping ticker to DataFrame
        """
        results = {}
        for ticker in tickers:
            results[ticker] = self.get_stock_data(ticker, period, use_cache=use_cache)
        return results
    
    def prefetch(self, tickers: list, periods: list = None):
        """
        Prefetch data for commonly used tickers to warm up cache
        
        Args:
            tickers: List of stock codes to prefetch
            periods: List of periods to prefetch (default ['6mo', '1y'])
        """
        if periods is None:
            periods = ['6mo', '1y']
        
        print(f"[Prefetch] Warming up cache for {len(tickers)} tickers across {len(periods)} periods...")
        for ticker in tickers:
            for period in periods:
                self.get_stock_data(ticker, period, use_cache=True)
        print(f"[Prefetch] Cache warmup complete. Cache size: {len(self._cache)}")
    
    def _fetch_from_yfinance(self, ticker: str, period: str) -> Optional[pd.DataFrame]:
        """get data from yfinance"""
        try:
            import yfinance as yf

            original_ticker = ticker

            # Fix for SPX (S&P 500)
            if ticker.upper() == 'SPX':
                ticker = '^GSPC'  # yfinance symbol for S&P 500
                print(f"[yfinance] Converting SPX: {original_ticker} -> {ticker}")
            
            # Fix for HK stocks - remove leading zeros
            elif ticker.isdigit() and len(ticker) == 5:
                # Convert 09988 -> 9988.HK (remove leading zero)
                hk_number = str(int(ticker))  # 09988 -> 9988
                ticker = f"{hk_number}.HK"
                print(f"[yfinance] Converting HK stock: {original_ticker} -> {ticker}")
            
            stock = yf.Ticker(ticker)
            data = stock.history(period=period)
            
            if data is not None and not data.empty:
                # standarlize
                data.columns = [col.lower() for col in data.columns]
                return data
            
        except Exception as e:
            print(f"[yfinance] Failed to fetch {ticker}: {e}")
            self.source_stats['yfinance']['fail'] += 1
        
        return None
    
    def _fetch_from_alpha_vantage(self, ticker: str, period: str) -> Optional[pd.DataFrame]:
        """from Alpha Vantage"""
        if not AlphaVantageConfig.API_KEY:
            print("[Alpha Vantage] API key not configured")
            return None
        
        try:
            from alpha_vantage.timeseries import TimeSeries

            # Convert ticker for Alpha Vantage
            original_ticker = ticker
            if ticker.isdigit() and len(ticker) == 5:
                # 09988 -> 09988.HKG or 9988.HK
                ticker = f"{ticker}.HKG"
                print(f"[Alpha Vantage] Converting HK stock: {original_ticker} -> {ticker}")
            
            self._rate_limit()  # limit
            
            ts = TimeSeries(key=AlphaVantageConfig.API_KEY, output_format='pandas')
            data, metadata = ts.get_daily(symbol=ticker, outputsize='compact')
            
            if data is not None and not data.empty:
                # rename to fit yfinance format
                data = data.rename(columns={
                    '1. open': 'open',
                    '2. high': 'high',
                    '3. low': 'low',
                    '4. close': 'close',
                    '5. volume': 'volume'
                })
                
                # filter by period 
                data = self._filter_by_period(data, period)
                
                # add adjusted close（not exist in Alpha Vantage ，replace with close）
                data['adj close'] = data['close']
                
                # rank by date
                data = data.sort_index()
                
                return data
            
        except Exception as e:
            print(f"[Alpha Vantage] Failed to fetch {ticker}: {e}")
            self.source_stats['alpha_vantage']['fail'] += 1
        
        return None
    
    def _filter_by_period(self, df: pd.DataFrame, period: str) -> pd.DataFrame:
        """filter by period """
        period_map = {
            '1mo': 30,
            '3mo': 90,
            '6mo': 180,
            '1y': 365,
            '2y': 730,
            '5y': 1825
        }
        
        days = period_map.get(period, 180)
        cutoff_date = pd.Timestamp.now() - pd.Timedelta(days=days)
        
        return df[df.index >= cutoff_date]
    
    def _generate_mock_data(self, ticker: str, period: str) -> pd.DataFrame:
        """Mock data"""
        period_map = {'1mo': 30, '3mo': 90, '6mo': 180, '1y': 365}
        days = period_map.get(period, 180)
        
        # generate date series
        end_date = pd.Timestamp.now().normalize()  # Remove time component
        start_date = end_date - pd.Timedelta(days=days)
        dates = pd.date_range(start=start_date, end=end_date, freq='D')

        # Ensure timezone-naive (critical for compatibility with yfinance data)
        if dates.tz is not None:
            dates = dates.tz_localize(None)
        
        # mock data series
        np.random.seed(hash(ticker) % 2**32)
        returns = np.random.normal(0.0005, 0.02, len(dates))
        price = 150.0  # base price
        prices = [price]
        for r in returns:
            price = price * (1 + r)
            prices.append(price)
        prices = prices[1:]
        
        # form DataFrame
        df = pd.DataFrame({
            'open': prices * np.random.uniform(0.99, 1.01, len(dates)),
            'high': prices * np.random.uniform(1.00, 1.03, len(dates)),
            'low': prices * np.random.uniform(0.97, 1.00, len(dates)),
            'close': prices,
            'volume': np.random.randint(1000000, 50000000, len(dates)),
            'adj close': prices
        }, index=dates)
        
        print(f"[Mock] Generated mock data for {ticker} ({days} days)")
        return df
    
    def get_source_stats(self) -> Dict:
        """data source statistic"""
        stats = self.source_stats.copy()
        stats['cache'] = self.get_cache_stats()
        return stats
    
    def get_current_price(self, ticker: str) -> Optional[float]:
        """get current price (uses cache)"""
        data = self.get_stock_data(ticker, period='1mo', use_cache=True)
        if data is not None and not data.empty:
            return data['close'].iloc[-1]
        return None
    
    def get_company_info(self, ticker: str) -> Dict[str, Any]:
        """get company info (no caching needed for this)"""
        try:
            import yfinance as yf
            stock = yf.Ticker(ticker)
            info = stock.info
            return {
                'name': info.get('longName', ticker),
                'sector': info.get('sector', 'Unknown'),
                'market_cap': info.get('marketCap', 0),
                'pe_ratio': info.get('trailingPE', 0)
            }
        except:
            return {'name': ticker, 'sector': 'Unknown', 'market_cap': 0, 'pe_ratio': 0}


# global
_data_fetcher = None

def get_data_fetcher(cache_ttl: int = 300) -> DataFetcher:
    """get data fetcher with optional cache TTL"""
    global _data_fetcher
    if _data_fetcher is None:
        _data_fetcher = DataFetcher(cache_ttl=cache_ttl)
    return _data_fetcher


def reset_data_fetcher(cache_ttl: int = 300):
    """Reset the global data fetcher instance (useful for testing)"""
    global _data_fetcher
    _data_fetcher = DataFetcher(cache_ttl=cache_ttl)
    print("[DataFetcher] Global instance reset")