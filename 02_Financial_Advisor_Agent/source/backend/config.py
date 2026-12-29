"""configuration"""
import os
from dotenv import load_dotenv

load_dotenv()


class AlphaVantageConfig:
    """Alpha Vantage API"""
    API_KEY = os.getenv('ALPHAVANTAGE_API_KEY', '')
    BASE_URL = 'https://www.alphavantage.co/query'
    RATE_LIMIT = 5  # every second
    RETRY_COUNT = 3
    RETRY_DELAY = 2  # second

class FinnhubConfig:
    """Finnhub API for news and sentiment"""
    API_KEY = os.getenv('FINNHUB_API_KEY', '')
    BASE_URL = 'https://finnhub.io/api/v1'
    RATE_LIMIT = 60  # per minute for free tier


class DataSourceConfig:
    """data source"""
    #1. yfinance, 2. alpha_vantage, 3. mock
    PRIMARY = 'yfinance'
    SECONDARY = 'alpha_vantage'
    FALLBACK = 'mock'
    
    # overtime
    TIMEOUT = 30