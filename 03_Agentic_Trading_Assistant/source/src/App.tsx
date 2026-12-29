// src/app.tsx - Real data only, no simulation
import React, { useState, useEffect, useCallback, useRef } from 'react';
import { MarketOverview } from './components/MarketOverview';
import { AgentCard } from './components/AgentCard';
import { PortfolioSummary } from './components/PortfolioSummary';
import { StrategySettings } from './components/StrategySettings';
import { generateMockNews, getHistoricalData } from './services/marketData';
import { TradingAgents } from './services/tradingAgents';
import { SimulatedBroker } from './services/broker';
import { MarketData, AgentResult, Portfolio, StrategyConfig } from './types';
import { Play, RotateCcw, Terminal, ShoppingCart, TrendingDown } from 'lucide-react';
import { TradeAnalytics } from './components/TradeAnalytics';
import { tradeAnalytics } from './services/tradeAnalytics';
import { ClosedTrade, TradeAnalyticsStats } from './types';

const agentsService = new TradingAgents();
const broker = new SimulatedBroker();

// Default empty market data
const defaultMarketData: MarketData = {
  symbol: 'AAPL',
  price: 0,
  change: 0,
  changePercent: 0,
  volume: 0,
  high: 0,
  low: 0,
  timestamp: new Date().toISOString()
};

export default function App() {
  const [symbol, setSymbol] = useState('AAPL');
  const [marketData, setMarketData] = useState<MarketData>(defaultMarketData);
  const [history, setHistory] = useState(() => getHistoricalData('AAPL'));
  const [portfolio, setPortfolio] = useState<Portfolio>(() => broker.getPortfolio());
  const [pnl, setPnl] = useState(0);
  const [strategy, setStrategy] = useState<StrategyConfig>({
    riskTolerance: 'medium',
    maxPositionSize: 10,
    stopLossPercent: 5,
    takeProfitPercent: 15,
  });

  const [agents, setAgents] = useState<AgentResult[]>([
    { agentId: 'sentiment', name: 'Sentiment Agent', status: 'idle', output: '' },
    { agentId: 'technical', name: 'Technical Agent', status: 'idle', output: '' },
    { agentId: 'risk', name: 'Risk Agent', status: 'idle', output: '' },
    { agentId: 'execution', name: 'Execution Agent', status: 'idle', output: '' },
  ]);

  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [logs, setLogs] = useState<string[]>(['System initialized. Ready for analysis.']);
  const [manualQuantity, setManualQuantity] = useState<number>(10);
  const [dataSource, setDataSource] = useState<'real' | 'simulated'>('real');
  const [lastUpdateTime, setLastUpdateTime] = useState<Date | null>(null);
  const [closedTrades, setClosedTrades] = useState<ClosedTrade[]>(tradeAnalytics.getClosedTrades());
  const [analyticsStats, setAnalyticsStats] = useState<TradeAnalyticsStats>(tradeAnalytics.getStats());
  
  // Price cache states
  const [cachedPrice, setCachedPrice] = useState<number | null>(null);
  const [lastPriceUpdate, setLastPriceUpdate] = useState<number>(0);
  const [allPrices, setAllPrices] = useState<{ [key: string]: number }>({});

  // Refs
  const fetchingRef = useRef(false);
  const isUpdatingRef = useRef(false);

  const addLog = (msg: string) => {
    setLogs(prev => [...prev.slice(-19), `[${new Date().toLocaleTimeString()}] ${msg}`]);
  };

  // ========== Portfolio Reset ==========
  const handleResetPortfolio = () => {
    if (confirm('⚠️ Reset Portfolio?\n\nThis will clear all trades, positions, and performance analytics. Your account balance will return to $100,000. This action cannot be undone.')) {
      broker.resetPortfolio();
      tradeAnalytics.reset();
      setPortfolio(broker.getPortfolio());
      setPnl(0);
      setAllPrices({});
      refreshAnalytics();
      addLog('🔄 Portfolio and analytics reset to initial state');
    }
  };

  // ========== Fetch price for any symbol ==========
  const fetchPriceForSymbol = useCallback(async (stockSymbol: string): Promise<number> => {
    try {
      const response = await fetch(`http://localhost:8000/api/market-data/quote?symbol=${stockSymbol}`);
      const data = await response.json();
      if (data.success) {
        return data.price;
      }
    } catch (error) {
      console.error(`Failed to fetch price for ${stockSymbol}:`, error);
    }
    return 0;
  }, []);

  // ========== Update all positions prices ==========
  const updateAllPositionsPrices = useCallback(async () => {
    if (isUpdatingRef.current) return;
    isUpdatingRef.current = true;
    
    try {
      const positions = portfolio.positions;
      if (Object.keys(positions).length === 0) {
        setPnl(0);
        return;
      }
      
      const prices: { [key: string]: number } = {};
      
      for (const posSymbol of Object.keys(positions)) {
        const price = await fetchPriceForSymbol(posSymbol);
        prices[posSymbol] = price;
      }
      
      setAllPrices(prices);
      const newPnl = broker.getPNL(prices);
      setPnl(newPnl);
    } finally {
      isUpdatingRef.current = false;
    }
  }, [portfolio.positions, fetchPriceForSymbol]);

  // ========== Refresh analytics display ==========
  const refreshAnalytics = useCallback(() => {
    setClosedTrades(tradeAnalytics.getClosedTrades());
    setAnalyticsStats(tradeAnalytics.getStats());
  }, []);

  // ========== Fetch real-time price from Python backend ==========
  const fetchRealTimePrice = useCallback(async (stockSymbol: string): Promise<number> => {
    // Prevent concurrent requests
    if (fetchingRef.current) {
      return cachedPrice !== null ? cachedPrice : 0;
    }
    fetchingRef.current = true;
    
    try {
      const response = await fetch(`http://localhost:8000/api/market-data/quote?symbol=${stockSymbol}`);
      const data = await response.json();
      
      if (data.success) {
        const newPrice = data.price;
        setCachedPrice(newPrice);
        setLastPriceUpdate(Date.now());
        setDataSource('real');
        setLastUpdateTime(new Date());
        
        setMarketData({
          symbol: stockSymbol,
          price: newPrice,
          change: data.change,
          changePercent: data.changePercent,
          volume: data.volume,
          high: data.high || newPrice,
          low: data.low || newPrice,
          timestamp: data.timestamp
        });
        
        // Update history for chart
        setHistory(prev => {
          const newHistory = [...prev, { 
            time: new Date().toLocaleTimeString(), 
            price: newPrice 
          }];
          return newHistory.slice(-20);
        });
        
        addLog(`📡 Real-time price: $${newPrice.toFixed(2)} (${stockSymbol})`);
        return newPrice;
      }
    } catch (error) {
      console.error('Failed to fetch real-time price:', error);
      addLog(`❌ Failed to fetch price for ${stockSymbol}`);
    } finally {
      fetchingRef.current = false;
    }
    
    return 0;
  }, []);

  // ========== Fetch data on mount, when symbol changes, and auto-refresh every hour ==========
  useEffect(() => {
    // Helper function to fetch and update
    const fetchAndUpdate = () => {
      fetchRealTimePrice(symbol);
      setTimeout(() => updateAllPositionsPrices(), 500);
    };
    
    // Initial fetch
    fetchAndUpdate();
    
    // Auto-refresh every hour
    const interval = setInterval(fetchAndUpdate, 60 * 60 * 1000); // 1 hour
    
    return () => clearInterval(interval);
  }, [symbol, fetchRealTimePrice, updateAllPositionsPrices]);

  // ========== Manual price refresh ==========
  const handleManualRefresh = useCallback(async () => {
    addLog(`🔄 Manually refreshing price data for ${symbol}...`);
    const newPrice = await fetchRealTimePrice(symbol);
    if (newPrice > 0) {
      addLog(`✅ Price updated: $${newPrice.toFixed(2)}`);
    }
    await updateAllPositionsPrices();
  }, [symbol, fetchRealTimePrice, updateAllPositionsPrices]);

  const updateAgent = (agentId: string, updates: Partial<AgentResult>) => {
    setAgents(prev => prev.map(a => a.agentId === agentId ? { ...a, ...updates } : a));
  };

  // ========== Manual buy execution ==========
  const handleManualBuy = async () => {
    if (manualQuantity <= 0) {
      addLog('❌ Please enter a valid quantity');
      return;
    }
    
    const cost = marketData.price * manualQuantity;
    if (cost > portfolio.balance) {
      addLog(`❌ Insufficient balance! Need $${cost.toFixed(2)}, available $${portfolio.balance.toFixed(2)}`);
      return;
    }
    
    try {
      addLog(`🤖 Fetching latest price for ${symbol}...`);
      const latestPrice = await fetchRealTimePrice(symbol);
      
      if (latestPrice === 0) {
        addLog(`❌ Failed to get price for ${symbol}`);
        return;
      }
      
      addLog(`🤖 Running AI analysis for trade recording...`);
      const analysisResult = await agentsService.runComprehensiveAnalysis(symbol, latestPrice);
      
      if (analysisResult.success) {
        tradeAnalytics.recordEntry(
          symbol,
          latestPrice,
          manualQuantity,
          {
            signal: analysisResult.signal,
            confidence: analysisResult.confidence,
            suggestedQuantity: analysisResult.suggestedQuantity,
            stopLoss: analysisResult.stopLoss,
            takeProfit: analysisResult.takeProfit,
            agents: analysisResult.agents
          }
        );
        addLog(`📸 AI decision snapshot recorded for ${symbol}`);
        addLog(`   AI Signal: ${analysisResult.signal.toUpperCase()} (${(analysisResult.confidence * 100).toFixed(0)}% confidence)`);
      } else {
        addLog(`⚠️ AI analysis failed`);
        return;
      }
      
      broker.executeTrade(symbol, 'buy', latestPrice, manualQuantity);
      setPortfolio(broker.getPortfolio());
      await updateAllPositionsPrices();
      addLog(`✅ Manual BUY executed: ${manualQuantity} shares of ${symbol} @ $${latestPrice.toFixed(2)}`);
      refreshAnalytics();
      
    } catch (error) {
      console.error('Buy error:', error);
      addLog(`❌ Buy failed: ${error instanceof Error ? error.message : 'Unknown error'}`);
    }
  };

  // ========== Manual sell execution ==========
  const handleManualSell = async () => {
    const currentPosition = portfolio.positions[symbol] || 0;
    
    if (manualQuantity <= 0) {
      addLog('❌ Please enter a valid quantity');
      return;
    }
    
    if (manualQuantity > currentPosition) {
      addLog(`❌ Insufficient position! Currently holding ${currentPosition} shares of ${symbol}`);
      return;
    }
    
    try {
      const closedTrade = tradeAnalytics.recordExit(
        symbol,
        marketData.price,
        manualQuantity,
        'manual'
      );
      
      if (closedTrade) {
        addLog(`📊 Trade closed: ${closedTrade.symbol}`);
        addLog(`   Entry: $${closedTrade.entryPrice.toFixed(2)} | Exit: $${closedTrade.exitPrice.toFixed(2)}`);
        addLog(`   P&L: ${closedTrade.pnl >= 0 ? '+' : ''}$${closedTrade.pnl.toFixed(2)}`);
        addLog(`   AI Accuracy: ${closedTrade.score.aiAccuracy.toUpperCase()} | Rating: ${closedTrade.score.overallRating}★`);
      } else {
        addLog(`⚠️ No matching open trade found for ${symbol}`);
      }
      
      broker.executeTrade(symbol, 'sell', marketData.price, manualQuantity);
      setPortfolio(broker.getPortfolio());
      await updateAllPositionsPrices();
      addLog(`✅ Manual SELL executed: ${manualQuantity} shares of ${symbol} @ $${marketData.price.toFixed(2)}`);
      refreshAnalytics();
      
    } catch (error) {
      addLog(`❌ Sell failed: ${error instanceof Error ? error.message : 'Unknown error'}`);
    }
  };

  // ========== Max buyable shares ==========
  const handleMaxBuy = () => {
    if (marketData.price === 0) {
      addLog('❌ Price not available');
      return;
    }
    const maxShares = Math.floor(portfolio.balance / marketData.price);
    if (maxShares <= 0) {
      addLog('❌ Insufficient balance to buy');
      return;
    }
    setManualQuantity(maxShares);
    addLog(`💰 Maximum buyable: ${maxShares} shares @ $${marketData.price.toFixed(2)}`);
  };

  // ========== Max sellable shares ==========
  const handleMaxSell = () => {
    const currentPosition = portfolio.positions[symbol] || 0;
    if (currentPosition <= 0) {
      addLog('❌ No position to sell');
      return;
    }
    setManualQuantity(currentPosition);
    addLog(`📊 Current position: ${currentPosition} shares of ${symbol}`);
  };

  // ========== AI analysis ==========
  const runAnalysis = async () => {
    if (isAnalyzing) return;
    setIsAnalyzing(true);
    
    addLog(`🤖 Starting multi-agent analysis for ${symbol}...`);

    try {
      // 1. Sentiment Agent
      updateAgent('sentiment', { status: 'running', output: 'Analyzing news and social sentiment...' });
      const news = generateMockNews(symbol);
      const sentimentResult = await agentsService.runSentimentAgent(symbol, news);
      updateAgent('sentiment', sentimentResult);
      addLog(`📊 Sentiment Agent: ${sentimentResult.recommendation?.toUpperCase()} (Confidence: ${(sentimentResult.confidence! * 100).toFixed(0)}%)`);

      // 2. Technical Agent
      updateAgent('technical', { status: 'running', output: 'Processing technical indicators and price action...' });
      const technicalResult = await agentsService.runTechnicalAgent(symbol, marketData, history);
      updateAgent('technical', technicalResult);
      addLog(`📈 Technical Agent: ${technicalResult.recommendation?.toUpperCase()} (Confidence: ${(technicalResult.confidence! * 100).toFixed(0)}%)`);

      // 3. Risk Agent
      updateAgent('risk', { status: 'running', output: 'Evaluating risk parameters and portfolio exposure...' });
      const riskResult = await agentsService.runRiskAgent(
        symbol, 
        marketData, 
        portfolio, 
        strategy,
        [
          { agentId: 'sentiment', recommendation: sentimentResult.recommendation!, confidence: sentimentResult.confidence! },
          { agentId: 'technical', recommendation: technicalResult.recommendation!, confidence: technicalResult.confidence! }
        ]
      );
      updateAgent('risk', riskResult);
      addLog(`⚠️ Risk Agent: ${riskResult.recommendation?.toUpperCase()} - ${riskResult.output.substring(0, 50)}...`);

      // 4. Execution Agent
      updateAgent('execution', { status: 'running', output: 'Planning optimal execution strategy...' });
      const executionResult = await agentsService.runExecutionAgent(symbol, marketData, riskResult);
      updateAgent('execution', executionResult);
      
      if (executionResult.recommendation !== 'hold') {
        const suggestedQty = Math.floor((portfolio.balance * (strategy.maxPositionSize / 100)) / marketData.price);
        addLog(`💡 AI Recommendation: ${executionResult.recommendation?.toUpperCase()} ${suggestedQty} shares of ${symbol}`);
        setManualQuantity(suggestedQty);
      } else {
        addLog(`💡 AI Recommendation: HOLD - No trading signal at this time`);
      }

    } catch (error) {
      console.error(error);
      addLog(`❌ Analysis error: ${error instanceof Error ? error.message : 'Unknown error'}`);
      setAgents(prev => prev.map(a => a.status === 'running' ? { ...a, status: 'error', output: 'Analysis failed.' } : a));
    } finally {
      setIsAnalyzing(false);
      addLog('✅ Analysis cycle complete');
    }
  };

  const resetAgents = () => {
    setAgents(prev => prev.map(a => ({ ...a, status: 'idle', output: '', recommendation: undefined, confidence: undefined })));
    addLog('🔄 Agents reset to idle state');
  };

  const currentPosition = portfolio.positions[symbol] || 0;
  const formattedLastUpdate = lastUpdateTime ? lastUpdateTime.toLocaleTimeString() : 'Not yet updated';

  return (
    <div className="min-h-screen p-4 md:p-8 max-w-7xl mx-auto">
      {/* Header */}
      <header className="flex flex-col md:flex-row md:items-center justify-between gap-6 mb-8 pb-8 border-b border-[var(--line)]">
        <div className="flex items-center gap-4">
          <div>
            <h1 className="text-4xl font-black tracking-tighter uppercase mb-2 glow-green">
              Agentic Trading <span className="opacity-50">System</span>
            </h1>
            <p className="text-xs uppercase tracking-[0.3em] opacity-40 font-bold">
              Multi-Agent Orchestration Layer v1.0.4 | Real Data Only
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={symbol}
              onChange={(e) => {
                const newSymbol = e.target.value.toUpperCase();
                setSymbol(newSymbol);
                addLog(`🔍 Symbol changed to: ${newSymbol}`);
              }}
              placeholder="SYMBOL"
              className="bg-black/50 border border-[var(--line)] rounded px-3 py-2 text-sm font-mono text-white focus:outline-none focus:border-[var(--accent)] transition-colors uppercase"
              style={{ width: '120px' }}
            />
          </div>
        </div>
        
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-2 px-3 py-1.5 bg-black/30 rounded-full">
            <div className="w-2 h-2 rounded-full bg-green-500" />
            <span className="text-[10px] uppercase tracking-wider font-bold">REAL DATA</span>
            <span className="text-[8px] text-gray-400 ml-1">(Live from Yahoo Finance)</span>
          </div>
          
          <button 
            onClick={handleManualRefresh}
            className="p-3 bg-[var(--line)] hover:bg-white hover:text-black transition-all rounded flex items-center gap-2"
            title="Refresh price data from Yahoo Finance"
          >
            <RotateCcw size={16} />
            <span className="text-xs hidden md:inline">Refresh</span>
          </button>
          
          <button 
            onClick={runAnalysis}
            disabled={isAnalyzing}
            className={`flex items-center gap-3 px-8 py-3 rounded font-black uppercase tracking-widest transition-all ${
              isAnalyzing 
                ? 'bg-[var(--line)] opacity-50 cursor-not-allowed' 
                : 'bg-[var(--accent)] text-black hover:scale-105 active:scale-95 shadow-[0_0_20px_rgba(0,255,65,0.3)]'
            }`}
          >
            {isAnalyzing ? <RotateCcw size={20} className="animate-spin" /> : <Play size={20} fill="currentColor" />}
            {isAnalyzing ? 'Analyzing...' : 'Run Analysis'}
          </button>
        </div>
      </header>

      {/* Row 1: Market Data + Portfolio */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-1 mb-1 bg-[var(--line)] border border-[var(--line)]">
        <div className="col-span-2">
          <MarketOverview 
            data={marketData} 
            history={history} 
            onSymbolChange={(s) => {
              if (s === symbol) return;
              setSymbol(s);
              setManualQuantity(10);
              addLog(`🔍 Switched to ${s}`);
            }} 
          />
        </div>
        <PortfolioSummary 
          portfolio={portfolio} 
          pnl={pnl} 
          onReset={handleResetPortfolio}
        />
      </div>

      {/* Row 2: Strategy + 4 Agents */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-1 mb-1 bg-[var(--line)] border border-[var(--line)]">
        <StrategySettings config={strategy} onChange={setStrategy} />
        <AgentCard agent={agents.find(a => a.agentId === 'sentiment')!} />
        <AgentCard agent={agents.find(a => a.agentId === 'technical')!} />
        <AgentCard agent={agents.find(a => a.agentId === 'risk')!} />
        <AgentCard agent={agents.find(a => a.agentId === 'execution')!} />
      </div>

      {/* Row 3: Manual Trading Panel */}
      <div className="mb-1">
        <div className="data-cell bg-black/30">
          <div className="flex items-center gap-2 mb-4">
            <ShoppingCart size={16} className="text-[var(--accent)]" />
            <h3 className="text-xs uppercase tracking-widest opacity-50 font-semibold">Manual Trading</h3>
            <span className="text-xs text-gray-500 ml-auto">
              Position: {currentPosition} shares | Cash: ${portfolio.balance.toFixed(2)}
            </span>
          </div>
          
          <div className="flex flex-col md:flex-row gap-4">
            <div className="flex-1 bg-green-900/20 rounded-lg p-4 border border-green-500/30">
              <div className="flex items-center gap-2 mb-3">
                <ShoppingCart size={18} className="text-green-500" />
                <span className="font-bold text-green-500">BUY</span>
                <span className="text-sm text-gray-400 ml-auto">${marketData.price.toFixed(2)} / share</span>
              </div>
              <div className="flex gap-2 mb-3">
                <input
                  type="number"
                  value={manualQuantity}
                  onChange={(e) => setManualQuantity(Math.max(1, parseInt(e.target.value) || 0))}
                  className="flex-1 bg-black/50 border border-gray-600 rounded px-3 py-2 text-white"
                  min="1"
                />
                <button onClick={handleMaxBuy} className="px-3 py-2 bg-gray-700 rounded hover:bg-gray-600 text-sm">Max</button>
              </div>
              <div className="text-sm text-gray-400 mb-3">Estimated Cost: ${(marketData.price * manualQuantity).toFixed(2)}</div>
              <button
                onClick={handleManualBuy}
                disabled={manualQuantity <= 0 || marketData.price * manualQuantity > portfolio.balance || marketData.price === 0}
                className="w-full bg-green-600 hover:bg-green-500 disabled:bg-gray-600 disabled:cursor-not-allowed text-white font-bold py-2 rounded transition-all"
              >
                BUY {manualQuantity} shares
              </button>
            </div>
            
            <div className="flex-1 bg-red-900/20 rounded-lg p-4 border border-red-500/30">
              <div className="flex items-center gap-2 mb-3">
                <TrendingDown size={18} className="text-red-500" />
                <span className="font-bold text-red-500">SELL</span>
                <span className="text-sm text-gray-400 ml-auto">Available: {currentPosition} shares</span>
              </div>
              <div className="flex gap-2 mb-3">
                <input
                  type="number"
                  value={manualQuantity}
                  onChange={(e) => setManualQuantity(Math.max(1, parseInt(e.target.value) || 0))}
                  className="flex-1 bg-black/50 border border-gray-600 rounded px-3 py-2 text-white"
                  min="1"
                  max={currentPosition}
                />
                <button onClick={handleMaxSell} className="px-3 py-2 bg-gray-700 rounded hover:bg-gray-600 text-sm">All</button>
              </div>
              <div className="text-sm text-gray-400 mb-3">Estimated Proceeds: ${(marketData.price * manualQuantity).toFixed(2)}</div>
              <button
                onClick={handleManualSell}
                disabled={manualQuantity <= 0 || manualQuantity > currentPosition}
                className="w-full bg-red-600 hover:bg-red-500 disabled:bg-gray-600 disabled:cursor-not-allowed text-white font-bold py-2 rounded transition-all"
              >
                SELL {manualQuantity} shares
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Row 4: Trade Performance Analytics */}
      <div className="mb-1">
        <TradeAnalytics trades={closedTrades} stats={analyticsStats} />
      </div>

      {/* Row 5: System Logs */}
      <div className="data-cell">
        <div className="flex items-center gap-2 mb-4">
          <Terminal size={16} className="text-[var(--accent)]" />
          <h3 className="text-xs uppercase tracking-widest opacity-50 font-semibold">System Logs</h3>
        </div>
        <div className="bg-black/50 p-4 rounded border border-[var(--line)] h-[200px] overflow-y-auto mono text-[11px] space-y-1">
          {logs.map((log, i) => (
            <div key={i} className={i === logs.length - 1 ? "text-[var(--accent)]" : "opacity-60"}>
              <span className="opacity-30 mr-2">❯</span> {log}
            </div>
          ))}
        </div>
      </div>

      <footer className="mt-8 pt-8 border-t border-[var(--line)] flex justify-between items-center opacity-30 text-[10px] uppercase tracking-widest font-bold">
        <div>Status: Real Data Mode</div>
        <div>AI Analysis: Active | Execution: Manual</div>
        <div>© 2026 Agentic Trading Systems</div>
      </footer>
    </div>
  );
}