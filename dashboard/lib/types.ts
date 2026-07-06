export type PortfolioRow = {
  index: number;
  token: string;
  symbol?: string;
  label?: string | null;
  trend_15m: number[];
  entry: number;
  price: number;
  peak: number;
  /** USDT paid at entry (entry price × qty). */
  invested: number;
  /** Current USDT market value of the position (price × qty). */
  amount: number;
  /** Base-asset units held (e.g. TON count); optional. */
  qty?: number;
  peak_val: number;
  pnl_pct: number;
  velocity?: number | null;
  rsi?: number | null;
  rs?: number | null;
  sentiment: string;
  is_cash?: boolean;
};

export type ClosedTradeRow = {
  id?: string;
  symbol: string;
  token: string;
  closed_at?: number;
  entered_at?: number | null;
  hold_minutes?: number | null;
  quantity?: number;
  entry_price?: number | null;
  exit_price?: number | null;
  invested_usdt: number;
  returned_usdt: number;
  pnl_usdt: number;
  pnl_pct: number;
  exit_reason: string;
  exit_label: string;
  exit_kind?: string;
};

export type ClosedTradesSummary = {
  count: number;
  wins: number;
  losses: number;
  invested_usdt: number;
  returned_usdt: number;
  pnl_usdt: number;
  pnl_pct: number;
};

export type CandidateCard = {
  symbol: string;
  token: string;
  price?: number;
  rsi?: number | null;
  velocity?: number | null;
  rs?: number | null;
  pump_4h_pct?: number | null;
  status_label: string;
};

export type BotStatus = {
  version?: number;
  generated_at?: number;
  use_testnet?: boolean;
  halted?: boolean;
  link_active?: boolean;
  header?: {
    active_portfolio_count?: number;
    net_equity_usdt?: number;
    returned_history_usdt?: number;
    returned_history_pct?: number;
  };
  portfolio_rows?: PortfolioRow[];
  closed_trades?: ClosedTradeRow[];
  closed_trades_summary?: ClosedTradesSummary;
  net_portfolio?: {
    /** Sum of INVESTED column (cash + positions). */
    invested_usdt?: number;
    /** Sum of CURRENT column; should match header net equity. */
    current_usdt?: number;
    /** Sum of PEAK VAL column. */
    peak_val_usdt?: number;
    /** PnL % from footer invested/current (matches column totals). */
    pnl_pct?: number;
    pnl_usdt?: number;
    net_equity?: number;
    positions_pnl_pct?: number;
    /** @deprecated use invested_usdt */
    gross?: number;
    /** @deprecated use peak_val_usdt */
    peak_value?: number;
  };
  strategy_bar?: {
    market_regime?: string;
    btc_ok?: boolean;
    liquidity_usdt?: number;
    open_slots?: number;
    max_slots?: number;
    per_trade_usdt?: number;
    heartbeat_time?: number;
    scanning_assets?: number;
  };
  candidate_radar?: CandidateCard[];
  universe?: string[];
  daily?: {
    pnl_usdt?: number;
    loss_cap_hit?: boolean;
  };
};
