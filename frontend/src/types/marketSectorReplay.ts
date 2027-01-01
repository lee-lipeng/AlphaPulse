export interface LhbSeatRow {
  rank: number;
  branch_name: string;
  seat_category: string;
  seat_label: string;
  classify_source?: string;
  buy_wan: number;
  sell_wan: number;
  net_wan: number;
  month_buy_count?: number | null;
  win_rate_3d?: number | null;
}

export interface LhbBranchStatItem {
  branch_name: string;
  stat_period: string;
  buy_count: number;
  sell_count: number;
  total_buy_yi: number;
  avg_buy_wan: number;
  win_rate_1d: number | null;
  win_rate_3d: number | null;
  avg_ret_3d: number | null;
  style_inferred: string;
  updated_at: string;
}

export interface LhbBranchLabelItem {
  id: number;
  branch_keyword: string;
  seat_category:
    | "locked_hot_money"
    | "pioneer_hot_money"
    | "quant_hf"
    | "lhasa_retail"
    | "institution"
    | "normal_branch";
  seat_label: string;
  note: string;
  source: string;
  updated_at?: string;
}

export interface LhbSeatProfile {
  symbol: string;
  name: string;
  trade_date: string;
  source: string;
  source_name: string;
  is_3day_list: boolean;
  reason?: string;
  profile_tag: string;
  profile_level: "bullish" | "neutral" | "warn" | "danger";
  score_adj: number;
  inst_net_yi: number;
  hot_money_net_yi: number;
  quant_net_yi: number;
  northbound_net_yi: number;
  quant_buy_ratio_pct: number;
  lhasa_buy_ratio_pct: number;
  lhasa_seat_count: number;
  highlight_seats: string[];
  risk_flags: string[];
  buy_seats: LhbSeatRow[];
  sell_seats: LhbSeatRow[];
  next_day_forecast?: import("./evolution").LhbStockForecast;
}

export interface HighRecognitionWatchItem {
  symbol: string;
  name: string;
  theme: string;
  tactical_role: string;
  recognition_score: number;
  price: number;
  pct_chg: number;
  continuous_boards: number;
  amount_yi: number;
  main_net_yi: number;
  hot_rank: number | null;
  hot_rank_change: number | null;
  lhb_tag: string | null;
  badges: string[];
  dimension_scores: {
    echelon_cycle: number;
    capital_strength: number;
    lhb_seat: number;
    popularity_gene: number;
    sector_drive: number;
    catalyst_risk: number;
  };
  news_catalysts: string[];
  scenarios: {
    position_hint: string;
    strong: { label: string; trigger: string; action: string };
    divergence: { label: string; trigger: string; action: string };
    weak: { label: string; trigger: string; action: string };
  };
}
