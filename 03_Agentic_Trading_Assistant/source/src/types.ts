export interface MarketData {
  symbol: string;
  price: number;
  change: number;
  changePercent: number;
  volume: number;
  high: number;
  low: number;
  timestamp: string;
}

export interface NewsItem {
  id: string;
  title: string;
  summary: string;
  source: string;
  sentiment: 'positive' | 'negative' | 'neutral';
  timestamp: string;
}

export interface AgentResult {
  agentId: string;
  name: string;
  status: 'idle' | 'running' | 'completed' | 'error';
  output: string;
  recommendation?: 'buy' | 'sell' | 'hold';
  confidence?: number;
  metrics?: Record<string, number>;  // backend add
  error?: string;                     // backend add
}

export interface Trade {
  id: string;
  symbol: string;
  type: 'buy' | 'sell';
  price: number;
  quantity: number;
  timestamp: string;
  status: 'filled' | 'pending' | 'cancelled';
}

export interface Portfolio {
  balance: number;
  positions: { [symbol: string]: number };
  trades: Trade[];
}

export interface StrategyConfig {
  riskTolerance: 'low' | 'medium' | 'high';
  maxPositionSize: number; // percentage of balance
  stopLossPercent: number;
  takeProfitPercent: number;
}

export interface HistoricalDataPoint {
  time: string;
  price: number;
}

// ========== New types for Trade Analytics ==========

export interface AgentSnapshot {
  recommendation: 'buy' | 'sell' | 'hold';
  confidence: number;
  metrics?: Record<string, number>;
}

export interface AIDecisionSnapshot {
  signal: 'buy' | 'sell' | 'hold';
  confidence: number;
  suggestedQuantity: number;
  stopLoss: number;
  takeProfit: number;
  agents: {
    sentiment: AgentSnapshot;
    technical: AgentSnapshot;
    risk: AgentSnapshot;
    execution: AgentSnapshot;
  };
}

export interface OpenTrade {
  id: string;
  symbol: string;
  entryDate: string;
  entryPrice: number;
  quantity: number;
  aiDecision: AIDecisionSnapshot;
}

export interface ClosedTrade {
  id: string;
  symbol: string;
  entryDate: string;
  exitDate: string;
  entryPrice: number;
  exitPrice: number;
  quantity: number;
  pnl: number;
  pnlPercent: number;
  aiDecision: AIDecisionSnapshot;
  exitReason: 'stop_loss' | 'take_profit' | 'manual' | 'ai_signal';
  score: {
    aiAccuracy: 'correct' | 'partial' | 'incorrect';
    confidenceAlignment: number;
    overallRating: 1 | 2 | 3 | 4 | 5;
  };
}

export interface TradeAnalyticsStats {
  totalTrades: number;
  winningTrades: number;
  losingTrades: number;
  winRate: number;
  totalPnl: number;
  avgPnl: number;
  maxWin: number;
  maxLoss: number;
  aiAccuracy: number;
  avgConfidence: number;
  agentAccuracy: {
    sentiment: number;
    technical: number;
    risk: number;
    execution: number;
  };
}