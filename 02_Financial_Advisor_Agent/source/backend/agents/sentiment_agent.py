import requests
import os
from datetime import datetime, timedelta
from .base import BaseAgent
from backend.data_fetcher import get_data_fetcher
from backend.config import FinnhubConfig

class SentimentAgent(BaseAgent):
    """Market Sentiment Analysis Agent"""
    
    def __init__(self, llm=None):
        super().__init__("SentimentAgent", llm)
        self.av_api_key = os.environ.get('ALPHAVANTAGE_API_KEY', 'demo')
        self.av_base_url = 'https://www.alphavantage.co/query'

        # Add Finnhub support for HK stocks
        self.finnhub_api_key = FinnhubConfig.API_KEY
        self.finnhub_base_url = FinnhubConfig.BASE_URL
    
    def analyze(self, context: dict) -> dict:
        """
        Execute sentiment analysis via Alpha Vantage Market News & Sentiment.
        Input:  {'ticker': 'AAPL', 'company_name': 'Apple Inc.'}
        Output: {'overall_sentiment': 'bullish/neutral/bearish',
                 'sentiment_score': float,
                 'key_news': [...],
                 'insider_sentiment': {},
                 'recommendation_trend': {}}
        """
        ticker = context.get('ticker', 'AAPL')
        company_name = context.get('company_name', ticker)

        # 1. Fetch raw news + sentiment feed from Alpha Vantage
        raw_articles = self._get_news(ticker)

        # 2. Let the LLM interpret the articles and produce structured sentiment
        llm_result = self._analyze_with_llm(ticker, company_name, raw_articles)

        return {
            "agent": self.name,
            "overall_sentiment": llm_result.get("overall_sentiment", "neutral"),
            "sentiment_score": llm_result.get("sentiment_score", 50.0),
            "news_sentiment": llm_result.get("news_sentiment", {}),
            "insider_sentiment": {},          # not provided by Alpha Vantage feed
            "recommendation_trend": {},       # not provided by Alpha Vantage feed
            "key_news": raw_articles[:5],
            "summary": llm_result.get("summary", "")
        }
    
    def _get_news(self, ticker: str) -> list:
        """        
        Fetch market news and sentiment.
        Primary: Alpha Vantage (works for US stocks)
        Fallback: Finnhub (works for HK and other markets).
        """
        # Try Alpha Vantage first
        articles = self._get_news_from_alpha_vantage(ticker)
        if articles:
            print(f"[SentimentAgent] Got {len(articles)} articles from Alpha Vantage for {ticker}")
            return articles
        
        # Fallback to Finnhub for HK stocks or when Alpha Vantage fails
        print(f"[SentimentAgent] Alpha Vantage returned no data, trying Finnhub for {ticker}")
        articles = self._get_news_from_finnhub(ticker)
        if articles:
            print(f"[SentimentAgent] Got {len(articles)} articles from Finnhub for {ticker}")
            return articles
        
        print(f"[SentimentAgent] No news data from any source for {ticker}")
        return []

    def _get_news_from_alpha_vantage(self, ticker: str) -> list:
        """Fetch market news and sentiment from Alpha Vantage."""
        try:
            params = {
                'function': 'NEWS_SENTIMENT',
                'tickers': ticker,
                'limit': 20,
                'apikey': self.av_api_key
            }
            response = requests.get(self.av_base_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            # Check if API returned error or no data
            if 'Information' in data or 'Note' in data:
                print(f"[SentimentAgent] Alpha Vantage API limit or error: {data.get('Information', data.get('Note', ''))}")
                return []
            
            articles = []
            for item in data.get('feed', []):
                # Locate per-ticker sentiment score inside the article
                ticker_sentiment = next(
                    (t for t in item.get('ticker_sentiment', [])
                     if t.get('ticker') == ticker),
                    {}
                )
                articles.append({
                    'title': item.get('title', ''),
                    'url': item.get('url', ''),
                    'time_published': item.get('time_published', ''),
                    'source': item.get('source', ''),
                    'overall_sentiment_label': item.get('overall_sentiment_label', 'Neutral'),
                    'overall_sentiment_score': float(item.get('overall_sentiment_score', 0)),
                    'ticker_sentiment_label': ticker_sentiment.get('ticker_sentiment_label', 'Neutral'),
                    'ticker_sentiment_score': float(ticker_sentiment.get('ticker_sentiment_score', 0)),
                    'relevance_score': float(ticker_sentiment.get('relevance_score', 0)),
                    'summary': item.get('summary', '')
                })
            return articles
        except Exception as e:
            print(f"[SentimentAgent] Error fetching Alpha Vantage news: {e}")
            return []

    def _get_news_from_finnhub(self, ticker: str) -> list:
        """Fetch news from Finnhub (supports HK stocks)."""
        if not self.finnhub_api_key:
            print("[SentimentAgent] Finnhub API key not configured")
            return []
        
        try:
            # Convert ticker for Finnhub (HK stocks need .HK suffix)
            finnhub_ticker = ticker
            if ticker.isdigit() and len(ticker) == 5:
                # 09988 -> 9988.HK
                hk_number = str(int(ticker))
                finnhub_ticker = f"{hk_number}.HK"
                print(f"[SentimentAgent] Finnhub ticker conversion: {ticker} -> {finnhub_ticker}")
            
            # Calculate date range (last 7 days)
            end_date = datetime.now()
            start_date = end_date - timedelta(days=7)
            
            params = {
                'symbol': finnhub_ticker,
                'token': self.finnhub_api_key,
                'from': start_date.strftime('%Y-%m-%d'),
                'to': end_date.strftime('%Y-%m-%d')
            }
            
            response = requests.get(
                f"{self.finnhub_base_url}/company-news",
                params=params,
                timeout=10
            )
            response.raise_for_status()
            data = response.json()
            
            if not data or not isinstance(data, list):
                return []
            
            # Convert Finnhub articles to same format as Alpha Vantage
            articles = []
            for item in data[:20]:  # Limit to 20 articles
                # Simple sentiment analysis based on title/summary keywords
                title = item.get('headline', '')
                summary = item.get('summary', '')
                text = (title + ' ' + summary).lower()
                
                # Simple keyword-based sentiment (fallback when no API sentiment)
                positive_keywords = ['surge', 'jump', 'rise', 'gain', 'positive', 'bullish', 'upbeat', 'strong', 'growth']
                negative_keywords = ['drop', 'fall', 'decline', 'negative', 'bearish', 'downbeat', 'weak', 'slump', 'selloff']
                
                positive_count = sum(1 for kw in positive_keywords if kw in text)
                negative_count = sum(1 for kw in negative_keywords if kw in text)
                
                if positive_count > negative_count:
                    sentiment_label = 'Bullish'
                    sentiment_score = 0.6 + min(0.3, positive_count * 0.1)
                elif negative_count > positive_count:
                    sentiment_label = 'Bearish'
                    sentiment_score = 0.3 - min(0.2, negative_count * 0.05)
                else:
                    sentiment_label = 'Neutral'
                    sentiment_score = 0.5
                
                articles.append({
                    'title': title,
                    'url': item.get('url', ''),
                    'time_published': str(item.get('datetime', '')),
                    'source': item.get('source', 'Finnhub'),
                    'overall_sentiment_label': sentiment_label,
                    'overall_sentiment_score': sentiment_score,
                    'ticker_sentiment_label': sentiment_label,
                    'ticker_sentiment_score': sentiment_score,
                    'relevance_score': 1.0,
                    'summary': summary[:500] if summary else title
                })
            
            return articles
            
        except Exception as e:
            print(f"[SentimentAgent] Finnhub error: {e}")
            return []

    def _analyze_with_llm(self, ticker: str, company_name: str, articles: list) -> dict:
        """
        Pass the raw articles to the LLM.
        The LLM returns a structured sentiment assessment with the same
        schema as the old rule-based pipeline.
        """
        if not self.llm:
            # Fallback: derive scores directly from Alpha Vantage labels
            return self._fallback_score(articles)

        prompt = f"""You are a professional financial sentiment analyst.
Analyze the following {len(articles)} recent news articles about {company_name} ({ticker})
retrieved from Alpha Vantage Market News & Sentiment API.

Articles (JSON):
{articles[:10]}

Return ONLY a valid JSON object with these exact keys:
{{
  "overall_sentiment": "bullish" | "neutral" | "bearish",
  "sentiment_score": <float 0-100>,
  "news_sentiment": {{
    "score": <float 0-100>,
    "positive": <int>,
    "negative": <int>,
    "neutral": <int>,
    "total": <int>
  }},
  "summary": "<concise 2-3 sentence English summary of market sentiment>"
}}

Rules:
- sentiment_score 0-40 = bearish, 41-59 = neutral, 60-100 = bullish
- Base your counts on ticker_sentiment_label per article
- Do not include any text outside the JSON object
"""
        try:
            response = self.llm.invoke(prompt)
            import json, re
            text = response.content if hasattr(response, 'content') else str(response)
            match = re.search(r'\{.*\}', text, re.DOTALL)
            if match:
                return json.loads(match.group())
        except Exception as e:
            print(f"[SentimentAgent] LLM analysis error: {e}")

        return self._fallback_score(articles)

    def _fallback_score(self, articles: list) -> dict:
        """Rule-based fallback when LLM is unavailable."""
        if not articles:
            return {
                "overall_sentiment": "neutral",
                "sentiment_score": 50.0,
                "news_sentiment": {"score": 50, "positive": 0, "negative": 0, "neutral": 0, "total": 0},
                "summary": "No news data available."
            }

        positive = sum(1 for a in articles if 'Bullish' in a.get('ticker_sentiment_label', ''))
        negative = sum(1 for a in articles if 'Bearish' in a.get('ticker_sentiment_label', ''))
        neutral  = len(articles) - positive - negative
        score    = round(50 + (positive - negative) * 50 / len(articles), 2)

        if score >= 60:
            label = "bullish"
        elif score <= 40:
            label = "bearish"
        else:
            label = "neutral"

        return {
            "overall_sentiment": label,
            "sentiment_score": score,
            "news_sentiment": {
                "score": score,
                "positive": positive,
                "negative": negative,
                "neutral": neutral,
                "total": len(articles)
            },
            "summary": (
                f"Sentiment score {score}/100 based on {len(articles)} articles "
                f"({positive} bullish, {negative} bearish, {neutral} neutral)."
            )
        }