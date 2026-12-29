"""Agent Orchestrator - Coordinates multi-agent execution with LLM autonomous trading decisions"""

from .sentiment_agent import SentimentAgent
from .technical_agent import TechnicalAgent
from .risk_agent import RiskAgent
from .decision_agent import DecisionAgent
from backend.brokers.moomoo_broker import MooMooBroker


class AgentOrchestrator:
    """
    Agent Orchestrator - Manages multi-agent collaboration workflow
    
    The Decision Agent uses LLM with tool calling to autonomously decide
    whether to execute trades based on sentiment, technical, and risk analysis.
    """
    
    def __init__(self, llm=None, simulator=None):
        """
        Initialize the orchestrator with all agents
        
        Args:
            llm: Language model instance for Decision Agent (e.g., ChatOllama)
            simulator: Trading simulator instance for executing trades
        """
        self.agents = {
            'sentiment': SentimentAgent(llm),
            'technical': TechnicalAgent(llm),
            'risk': RiskAgent(llm),
            'decision': DecisionAgent(llm)
        }
        
        # Store simulator reference for trade execution
        self._simulator = simulator
        
        # Track execution statistics
        self.execution_stats = {
            'total_analyses': 0,
            'trades_executed': 0,
            'trades_skipped': 0
        }
        self.broker = MooMooBroker()
        print("[Orchestrator] MooMoo broker initialized (SIMULATE mode)")
        
    @property
    def simulator(self):
        """Lazy load trading simulator to avoid circular imports"""
        if self._simulator is None:
            from backend.trading.simulator import TradingSimulator
            self._simulator = TradingSimulator()
        return self._simulator
    
    def analyze(self, ticker: str, company_name: str = None,
                risk_tolerance: str = 'moderate',
                portfolio_value: float = 100000,
                current_position: dict = None,
                auto_trade_override: bool = None) -> dict:
        """
        Execute complete investment analysis workflow
        
        The Decision Agent (with LLM) autonomously decides whether to trade
        by analyzing sentiment, technical, and risk data.
        
        Args:
            ticker: Stock symbol to analyze
            company_name: Company name (optional)
            risk_tolerance: conservative/moderate/aggressive
            portfolio_value: Total portfolio value in USD
            current_position: Existing positions (optional)
            auto_trade_override: Enable/disable auto-trading (deprecated in LLM mode)
        
        Returns:
            Dictionary containing all analysis results and trade execution info
        """
        # Update statistics
        self.execution_stats['total_analyses'] += 1
        
        # Build initial context
        context = {
            'ticker': ticker.upper(),
            'company_name': company_name or ticker.upper(),
            'risk_tolerance': risk_tolerance,
            'portfolio_value': portfolio_value,
            'current_position': current_position or {}
        }
        
        results = {}
        
        # Step 1: Sentiment Analysis
        print(f"[AgentOrchestrator] Running SentimentAgent for {ticker}...")
        try:
            sentiment_result = self.agents['sentiment'].analyze(context)
            if sentiment_result is None:
                sentiment_result = {"error": "Sentiment analysis returned None", "signal": "neutral"}
        except Exception as e:
            print(f"[AgentOrchestrator] SentimentAgent error: {e}")
            sentiment_result = {"error": str(e), "signal": "neutral"}
        results['sentiment'] = sentiment_result
        context['sentiment'] = sentiment_result
        
        # Step 2: Technical Analysis
        print(f"[AgentOrchestrator] Running TechnicalAgent for {ticker}...")
        try:
            technical_result = self.agents['technical'].analyze(context)
            if technical_result is None:
                technical_result = {"error": "Technical analysis returned None", "signal": "hold"}
        except Exception as e:
            print(f"[AgentOrchestrator] TechnicalAgent error: {e}")
            technical_result = {"error": str(e), "signal": "hold"}
        results['technical'] = technical_result
        context['technical'] = technical_result
        
        # Step 3: Risk Analysis
        print(f"[AgentOrchestrator] Running RiskAgent for {ticker}...")
        try:
            risk_result = self.agents['risk'].analyze(context)
            if risk_result is None:
                risk_result = {"error": "Risk analysis returned None", "risk_level": "medium"}
        except Exception as e:
            print(f"[AgentOrchestrator] RiskAgent error: {e}")
            risk_result = {"error": str(e), "risk_level": "medium"}
        results['risk'] = risk_result
        context['risk'] = risk_result
        
        # Step 4: Decision Analysis (LLM with tool calling)
        print(f"[AgentOrchestrator] Running DecisionAgent (LLM autonomous mode) for {ticker}...")
        # missing data
        missing_data = []
        if sentiment_result is None or sentiment_result.get('error'):
            missing_data.append("sentiment")
        if technical_result is None or technical_result.get('error'):
            missing_data.append("technical")
        if risk_result is None or risk_result.get('error'):
            missing_data.append("risk")

        if missing_data:
            context['warning'] = f"Warning: {', '.join(missing_data)} analysis data unavailable. Make decision based on available data only."
            print(f"[AgentOrchestrator] ⚠️ Missing data: {', '.join(missing_data)}")
        
        decision_result = self.agents['decision'].analyze(context)
        results['decision'] = decision_result
        
        # Step 5: Execute trade if LLM requested it
        trade_execution_result = self._execute_llm_trade_request(
            ticker, 
            decision_result, 
            technical_result,
            portfolio_value
        )
        results['trade_execution'] = trade_execution_result
        
        # Update statistics based on execution
        if trade_execution_result.get('executed', False):
            self.execution_stats['trades_executed'] += 1
        else:
            self.execution_stats['trades_skipped'] += 1
        
        # Generate comprehensive report
        report = self._generate_report(ticker, results)
        results['report'] = report
        
        # Add orchestrator metadata
        results['orchestrator_metadata'] = {
            'auto_trade_mode': 'llm_autonomous',
            'execution_stats': self.execution_stats
        }
        
        return results
    
    def _execute_llm_trade_request(self, ticker: str, decision: dict, 
                                    technical: dict, portfolio_value: float) -> dict:
        """
        Execute trade if the LLM requested it via tool calling
        
        The Decision Agent's LLM decides whether to call execute_trade or skip_trade.
        This method executes the requested action.
        
        Args:
            ticker: Stock symbol
            decision: DecisionAgent output containing should_execute and execution_params
            technical: TechnicalAgent output for current price
            portfolio_value: Total portfolio value
        
        Returns:
            Trade execution result dictionary
        """
        should_execute = decision.get('should_execute', False)
        execution_params = decision.get('execution_params', {})
        decision_action = decision.get('decision', 'hold')
        
        # Check if LLM requested to skip trade
        if not should_execute:
            skip_reason = execution_params.get('reason', 'LLM determined trading is not favorable')
            print(f"[AgentOrchestrator] LLM DECIDED TO SKIP TRADE: {skip_reason}")
            return {
                'executed': False,
                'action': 'skip',
                'confidence': decision.get('confidence', 0),
                'message': skip_reason,
                'mode': 'llm_autonomous',
                'llm_decision': decision_action
            }
        
        # LLM requested trade execution
        action = execution_params.get('action', decision_action)
        confidence = execution_params.get('confidence', decision.get('confidence', 0))
        reasoning = execution_params.get('reasoning', 'LLM autonomous trading decision')
        current_price = technical.get('current_price', 0)
        
        # Validate trade parameters
        if action not in ['buy', 'sell', 'strong_buy', 'strong_sell']:
            return {
                'executed': False,
                'action': action,
                'confidence': confidence,
                'message': f'Invalid action "{action}". Must be buy, sell, strong_buy, or strong_sell.',
                'mode': 'llm_autonomous'
            }
        
        if current_price <= 0:
            return {
                'executed': False,
                'action': action,
                'confidence': confidence,
                'message': f'Invalid price ${current_price}. Cannot execute trade.',
                'mode': 'llm_autonomous'
            }
        
        # Execute the trade using simulator
        print(f"[AgentOrchestrator] LLM REQUESTED TRADE: Executing {action.upper()} for {ticker} "
              f"(confidence: {confidence}%)")
        print(f"[AgentOrchestrator] LLM Reasoning: {reasoning}")

        # ========== call moomoo ==========
        #  20%
        trade_value = portfolio_value * 0.2
        quantity = int(trade_value / current_price)
        
        if quantity <= 0:
            print(f"[AgentOrchestrator] Quantity too low: {quantity}")
            # try simulator，record warnings
            quantity = 1  # minimun 1
        
        # call moomoo 
        moomoo_result = None
        try:
            moomoo_result = self.broker.place_order(ticker, action, quantity, current_price)
            if moomoo_result.get('success'):
                print(f"[AgentOrchestrator] ✅ MooMoo order placed: {quantity} {ticker} @ ${current_price}")
            else:
                print(f"[AgentOrchestrator] ❌ MooMoo order failed: {moomoo_result.get('error')}")
        except Exception as e:
            print(f"[AgentOrchestrator] MooMoo error: {e}")
            moomoo_result = {'success': False, 'error': str(e)}
        
        # ================================================        
        try:
            trade_result = self.simulator.execute_trade(
                ticker=ticker,
                action=action,
                price=current_price,
                confidence=confidence,
                reason=reasoning
            )
        except Exception as e:
            print(f"[AgentOrchestrator] Simulator error: {e}")
            trade_result = {'executed': False, 'message': f'Simulator error: {e}', 'trade': None}
        
        return {
            'executed': moomoo_result.get('success', False) or trade_result.get('executed', False),
            'action': action,
            'confidence': confidence,
            'quantity': quantity,
            'price': current_price,
            'total_value': quantity * current_price,
            'moomoo': moomoo_result,
            'simulator': trade_result.get('trade'),
            'message': f"MooMoo: {'✅ Success' if moomoo_result.get('success') else '❌ Failed'}, Simulator: {trade_result.get('message', 'N/A')}",
            'mode': 'llm_autonomous',
            'llm_decision': decision_action,
            'llm_reasoning': reasoning
        }
    
    def get_portfolio_summary(self) -> dict:
        """Get current portfolio status from simulator"""
        return self.simulator.get_portfolio_summary()
    
    def get_trade_history(self) -> list:
        """Get all executed trades from simulator"""
        return self.simulator.trade_history
    
    def get_execution_stats(self) -> dict:
        """Get orchestrator execution statistics"""
        return {
            **self.execution_stats,
            'auto_trade_mode': 'llm_autonomous'
        }
    
    def reset_stats(self):
        """Reset execution statistics"""
        self.execution_stats = {
            'total_analyses': 0,
            'trades_executed': 0,
            'trades_skipped': 0
        }
    
    def _generate_report(self, ticker: str, results: dict) -> str:
        """
        Generate comprehensive analysis report including LLM decision and trade execution
        
        Args:
            ticker: Stock symbol
            results: Dictionary containing all analysis results
        
        Returns:
            Formatted report string
        """
        sentiment = results.get('sentiment', {})
        technical = results.get('technical', {})
        risk = results.get('risk', {})
        decision = results.get('decision', {})
        trade_execution = results.get('trade_execution', {})
        
        # Extract decision details
        decision_action = decision.get('decision', 'N/A')
        decision_confidence = decision.get('confidence', 0)
        recommendation = decision.get('recommendation', 'Analysis in progress...')
        
        # Extract trade execution details
        trade_executed = trade_execution.get('executed', False)
        trade_mode = trade_execution.get('mode', 'N/A')
        trade_message = trade_execution.get('message', 'N/A')
        llm_reasoning = trade_execution.get('llm_reasoning', 'N/A')
        
        # Build trade execution section
        if trade_executed:
            trade = trade_execution.get('trade', {})
            trade_section = f"""
║ [TRADE EXECUTION - SUCCESS]                                   ║
║   Action: {trade_execution.get('action', 'N/A').upper()}                                    ║
║   Shares: {trade.get('shares', 'N/A')}                                        ║
║   Price: ${trade.get('price', 'N/A')}                                        ║
║   Confidence: {trade_execution.get('confidence', 0)}%                                      ║
║   LLM Reasoning: {llm_reasoning[:60]}...                ║
"""
        else:
            trade_section = f"""
║ [TRADE EXECUTION - SKIPPED]                                   ║
║   Mode: {trade_mode}                                          ║
║   Reason: {trade_message[:60]}...                   ║
"""
        
        report = f"""
╔══════════════════════════════════════════════════════════════╗
║           AI Investment Advisor Report - {ticker}                    ║
╠══════════════════════════════════════════════════════════════╣
║ [SENTIMENT ANALYSIS]                                          ║
║   {sentiment.get('summary', 'Analysis in progress...')}
║                                                              ║
║ [TECHNICAL ANALYSIS]                                         ║
║   Current Price: ${technical.get('current_price', 'N/A')}                               ║
║   {technical.get('summary', 'Analysis in progress...')}
║                                                              ║
║ [RISK ANALYSIS]                                              ║
║   {risk.get('summary', 'Analysis in progress...')}
║   VaR(95%): {risk.get('var_95', 'N/A')}% │ Max Drawdown: {abs(risk.get('max_drawdown', 0)):.1f}% │ Beta: {risk.get('beta', 'N/A')}
║                                                              ║
║ [LLM DECISION]                                               ║
║   Final Decision: {decision_action} (Confidence: {decision_confidence}%)
║   {recommendation}
║                                                              ║
{trade_section}
║                                                              ║
║ [AUTO-TRADE MODE]                                            ║
║   Mode: LLM Autonomous (Tool Calling)                        ║
║   The AI agent decided autonomously whether to trade.        ║
╚══════════════════════════════════════════════════════════════╝
        """
        return report
    
    def get_status(self) -> dict:
        """
        Get current orchestrator status for monitoring
        
        Returns:
            Dictionary with orchestrator status information
        """
        return {
            'agents_loaded': list(self.agents.keys()),
            'auto_trade_mode': 'llm_autonomous',
            'simulator_available': self._simulator is not None,
            'execution_stats': self.execution_stats,
            'portfolio': self.get_portfolio_summary()
        }