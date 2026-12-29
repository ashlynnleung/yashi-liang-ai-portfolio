"""Decision Agent - Integrates analysis results and makes autonomous trading decisions"""

import json
from .base import BaseAgent
import re


class DecisionAgent(BaseAgent):
    """Decision Agent - LLM-powered autonomous trading decision maker"""
    
    def __init__(self, llm=None):
        super().__init__("DecisionAgent", llm)
        self.trade_executed = False
        self.execution_result = None
    
    def _get_trading_tools(self):
        """Define trading tools available to LLM"""
        return [
            {
                "type": "function",
                "function": {
                    "name": "execute_trade",
                    "description": "Execute a simulated trade based on the analysis. Call this ONLY when you are confident about the trade.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": ["buy", "sell", "strong_buy", "strong_sell"],
                                "description": "Trading action to execute"
                            },
                            "ticker": {
                                "type": "string",
                                "description": "Stock symbol to trade"
                            },
                            "confidence": {
                                "type": "integer",
                                "description": "Confidence level in this decision (0-100)",
                                "minimum": 0,
                                "maximum": 100
                            },
                            "reasoning": {
                                "type": "string",
                                "description": "Brief reasoning for this trade execution"
                            }
                        },
                        "required": ["action", "ticker", "confidence", "reasoning"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "skip_trade",
                    "description": "Skip trading when conditions are not favorable. Call this instead of execute_trade if you think trading is not appropriate.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "reason": {
                                "type": "string",
                                "description": "Reason for skipping the trade"
                            }
                        },
                        "required": ["reason"]
                    }
                }
            }
        ]
    
    def analyze(self, context: dict) -> dict:
        """
        Execute autonomous trading decision using LLM with tool calling
        
        The LLM will:
        1. Review all analysis results (sentiment, technical, risk)
        2. Decide whether to trade or not
        3. If trading, call execute_trade tool
        4. If not trading, call skip_trade tool
        """
        sentiment = context.get('sentiment', {})
        technical = context.get('technical', {})
        risk = context.get('risk', {})
        risk_tolerance = context.get('risk_tolerance', 'moderate')
        ticker = context.get('ticker', 'UNKNOWN')
        portfolio_value = context.get('portfolio_value', 100000)
        
        # Reset execution state
        self.trade_executed = False
        self.execution_result = None

        # ========== warning ==========
        warning = context.get('warning', '')
        warning_section = ""
        if warning:
            warning_section = f"""
⚠️⚠️⚠️ DATA AVAILABILITY WARNING ⚠️⚠️⚠️

{warning}

IMPORTANT: Make decision based ONLY on available data. If critical data missing, recommend HOLD.
"""
    # =====================================
        
        # Build comprehensive prompt for LLM
        prompt = f"""You are an autonomous AI trading agent managing a ${portfolio_value:,.0f} portfolio.

## Current Market Analysis for {ticker}

{warning_section}
## Current Market Analysis for {ticker}

### Sentiment Analysis
{sentiment.get('summary', 'No sentiment data available')}
Sentiment Score: {sentiment.get('sentiment_score', 50)}/100
Market Mood: {sentiment.get('overall_sentiment', 'neutral')}

### Technical Analysis
{technical.get('summary', 'No technical data available')}
Current Price: ${technical.get('current_price', 'N/A')}
Technical Signal: {technical.get('signal', 'hold')}
Trend: {technical.get('trend', 'neutral')}
RSI: {technical.get('indicators', {}).get('rsi', 'N/A')}

### Risk Assessment
{risk.get('summary', 'No risk data available')}
Risk Score: {risk.get('risk_score', 50)}/100
Risk Level: {risk.get('risk_level', 'medium')}
Suggested Position: {risk.get('suggested_position_pct', 20)}%
Max Drawdown: {abs(risk.get('max_drawdown', 0))}%

### User Profile
Risk Tolerance: {risk_tolerance}

## Your Task
Based on the analysis above, decide whether to execute a trade.

**Decision Guidelines:**
- STRONG BUY/BUY: When sentiment is bullish AND technical signal is positive AND risk level is low/medium
- STRONG SELL/SELL: When sentiment is bearish AND technical signal is negative AND risk level is high
- HOLD/SKIP: When signals are mixed, risk is high for conservative users, or confidence is low

**Risk-Based Adjustments:**
- Conservative users: Only trade with high confidence (75%+), avoid high risk assets
- Aggressive users: Can trade with moderate confidence (60%+), accept higher risk
- Moderate users: Balance between risk and reward

**Important:**
Return ONLY valid JSON (no other text) in this format:
{{"action": "buy/sell/hold", "confidence": 0-100, "reasoning": "your reasoning here"}}

Now make your decision. You MUST call either execute_trade or skip_trade tool."""
        
        # If LLM is available, use it with tool calling
        if self.llm:
            try:
                response = self.llm.invoke(prompt)
                
                if response is None:
                    return self._fallback_decision(context)
                
                content = response.content if hasattr(response, 'content') else str(response)
                
                json_match = re.search(r'\{.*\}', content, re.DOTALL)
                if json_match:
                    result = json.loads(json_match.group())
                    action = result.get('action', 'hold')
                    confidence = result.get('confidence', 50)
                    reasoning = result.get('reasoning', '')
                    
                    if action in ['buy', 'sell']:
                        self.trade_executed = True
                        self.execution_result = {
                            'executed': True,
                            'action': action,
                            'ticker': context.get('ticker'),
                            'confidence': confidence,
                            'reasoning': reasoning
                        }
                        print(f"[DecisionAgent] LLM DECIDED TO {action.upper()} (confidence: {confidence}%)")
                    else:
                        self.trade_executed = False
                        self.execution_result = {
                            'executed': False,
                            'reason': reasoning or 'LLM recommended hold'
                        }
                        print(f"[DecisionAgent] LLM DECIDED TO HOLD")
                else:
                    # if not JSON，use fallback
                    return self._fallback_decision(context)
            
            except Exception as e:
                print(f"[DecisionAgent] LLM error: {e}")
                return self._fallback_decision(context)

        else:
            # No LLM available, use fallback rule-based decision
            return self._fallback_decision(context)

        # Build final decision output
        decision = self._extract_decision_from_execution()

        return {
            "agent": self.name,
            "decision": decision['action'],
            "confidence": decision['confidence'],
            "should_execute": self.trade_executed,
            "execution_params": self.execution_result,
            "recommendation": decision['recommendation'],
            "summary": f"Decision: {decision['action']}. "
                    f"Auto-execution: {'YES' if self.trade_executed else 'NO'}. "
                    f"{decision['recommendation'][:100]}..."
        }
    
    def _extract_decision_from_execution(self) -> dict:
        """Extract decision info from execution result"""
        if self.trade_executed and self.execution_result:
            return {
                'action': self.execution_result.get('action', 'hold'),
                'confidence': self.execution_result.get('confidence', 70),
                'recommendation': self.execution_result.get('reasoning', 'LLM determined trade is favorable')
            }
        else:
            return {
                'action': 'hold',
                'confidence': 50,
                'recommendation': self.execution_result.get('reason', 'LLM determined trading is not favorable at this time')
            }
    
    def _fallback_decision(self, context: dict) -> dict:
        """Fallback rule-based decision when LLM is unavailable"""
        sentiment = context.get('sentiment', {})
        technical = context.get('technical', {})
        risk = context.get('risk', {})
        
        sentiment_score = sentiment.get('sentiment_score', 50)
        tech_signal = technical.get('signal', 'hold')
        risk_level = risk.get('risk_level', 'medium')
        
        # Simple rule-based decision
        if tech_signal in ['strong_buy', 'buy'] and sentiment_score >= 60 and risk_level != 'high':
            action = 'buy'
            confidence = 70
            should_execute = True
            recommendation = "Technical and sentiment indicators align positively with acceptable risk."
        elif tech_signal in ['strong_sell', 'sell'] and sentiment_score <= 40:
            action = 'sell'
            confidence = 70
            should_execute = True
            recommendation = "Technical and sentiment indicators suggest downward movement."
        else:
            action = 'hold'
            confidence = 50
            should_execute = False
            recommendation = "Mixed signals or elevated risk. Maintain current position."
        
        return {
            "agent": self.name,
            "decision": action,
            "confidence": confidence,
            "should_execute": should_execute,
            "execution_params": None,
            "recommendation": recommendation,
            "summary": f"Decision: {action} (fallback mode). Auto-execution: {'YES' if should_execute else 'NO'}"
        }
    
    def get_execution_result(self) -> dict:
        """Return the execution result from the last analysis"""
        return {
            'executed': self.trade_executed,
            'result': self.execution_result
        }