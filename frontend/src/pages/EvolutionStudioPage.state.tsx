import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { toast } from "../stores/toast";
import type {
  EvolutionAutonomyLevel,
  EvolutionProposalItem,
  EvolutionRegimeCode,
  LhbActionProbs,
  LhbBranchDeepProfileResponse,
  LhbStockForecast,
  PolicyDomainCatalogItem,
  PolicyFieldMeta,
} from "../types/evolution";
import { type SecuritySearchResolution } from "../components/ui/primitives";

/** PolicyRegistry 策略域全量参数中文化映射表（去黑箱化） */
export function needsReplayEvidence(result: Record<string, unknown>): boolean {
  return result.evidence_passed === false ||
    (result.requires_manual_approval === true && !result.evidence_passed) ||
    result.evidence_mode === "cold_start_shadow_required";
}

const POLICY_FIELD_CN: Record<string, string> = {
  positive_min: "新闻正向触发分",
  negative_min: "新闻负向触发分（绝对值）",
  pcr_high: "持仓量 PCR 上限",
  pcr_low: "持仓量 PCR 下限",
  gex_scale: "Gamma 敞口评分倍数",
  min_turnover_yuan: "异动预警最低成交额（元）",
  // 域 1：顺指数周期识别
  bull_index_score_min: "趋势主升最低指数分",
  bear_index_score_max: "退潮防守最高指数分",
  hot_sentiment_min: "情绪主升最低温度",
  hot_broken_rate_max: "情绪主升最大炸板率(%)",
  fan_volume_ratio_max: "电风扇轮动量能比上限",
  bear_breadth_ma20_max: "退潮防守MA20宽度上限(%)",
  trend_breadth_ma60_min: "趋势牛MA60宽度下限(%)",
  hysteresis_points: "周期退出缓冲分",
  bear_sentiment_max: "退潮情绪上限",
  bear_broken_rate_min: "退潮炸板率下限(%)",
  hot_index_score_min: "情绪主升指数分下限",
  hot_min_boards: "情绪主升连板高度",
  hot_volume_ratio_min: "情绪主升量能比下限",
  regime_position_multiplier: "顺周期仓位调节倍率",
  preferred_style: "顺周期主攻风格",
  preferred_strategies: "顺周期优先策略清单",
  // 域 2：盘中红绿灯总闸门
  w_sentiment: "短线情绪得分权重",
  w_broken: "实时炸板率惩罚权重",
  w_breadth: "全市场涨跌广度权重",
  w_basis: "期指基差情绪权重",
  w_volume: "成交量能预期权重",
  offensive_score_min: "进攻局总闸门下限",
  offensive_broken_max: "进攻局最大炸板率(%)",
  defensive_score_max: "防守局总闸门上限",
  defensive_broken_min: "触发防守局炸板率(%)",
  defensive_limit_down_min: "触发防守局跌停家数",
  offensive_position_cap_pct: "进攻局总仓位上限(%)",
  divergence_position_cap_pct: "分歧局总仓位上限(%)",
  defensive_position_cap_pct: "防守局总仓位上限(%)",
  // 域 3：七大盘中实战策略矩阵
  multipliers: "各盘中策略动态可靠度倍率",
  cooled_strategies: "保护性冷却观察策略清单",
  cooled_confidence_cap: "冷却策略置信度上限",
  max_dist_vwap_pct: "追高偏离均价上限(%) · 策略 01/02/04/05，01 最高 3.8%",
  tail_min_above_vwap_ratio: "尾盘先手站稳均价时长占比",
  tail_max_ret_5m: "尾盘防偷袭5分钟最大涨速(%)",
  w2s_min_open_pct: "弱转强竞价高开下限(%)",
  w2s_max_open_pct: "弱转强竞价高开上限(%)",
  w2s_min_auction_ratio_pct: "弱转强竞价占昨额下限(%)",
  vwap_min_above_ratio: "回踩VWAP低吸日内强势占比",
  seal_decay_alert_pct: "防炸板1分钟封单衰减警戒(%)",
  t0_min_net_spread_pct: "持仓做T最小净降本空间(%)",
  lhb_dump_penalty_weight: "龙虎榜砸盘概率扣分权重",
  lhb_lock_boost_weight: "龙虎榜锁仓共振加分权重",
  min_emit_confidence: "策略信号展示最低置信分",
  // 域 4：龙虎榜席位动力学
  decay_half_life_days: "席位战绩时间衰减半衰期(日)",
  bayes_prior_strength: "贝叶斯先验等效样本强度",
  drift_js_threshold: "席位风格漂移JS散度阈值",
  alliance_pmi_min: "协同马甲军团最小PMI",
  alliance_same_exit_min: "马甲军团最小次日同步卖出率",
  toxic_synergy_alpha_max: "毒药同车超额收益警戒(%)",
  score_w_lock_hold: "锁仓格局概率正向权重",
  score_w_add_position: "分歧加仓概率正向权重",
  score_w_sell_strength: "冲高兑现概率微调权重",
  score_w_intraday_t0: "高频量化做T负向权重",
  score_w_dump_open: "次日核砸概率负向权重",
  w_echelon: "观察池梯队周期权重",
  w_capital: "观察池资金承接权重",
  w_lhb: "观察池龙虎席位权重",
  w_popularity: "观察池人气基因权重",
  w_sector: "观察池板块带动权重",
  w_catalyst: "观察池消息催化权重",
  // 域 5：跨市场资金共振
  w_global_cross_border: "L1全球流动性与跨境权重",
  w_national_etf: "L2国家队宽基ETF权重",
  w_derivatives_inst: "L3期权与中金所机构权重",
  w_domestic_cycle: "L4国内五维顶底周期权重",
  w_sector_rrg: "L5行业RRG轮动权重",
  w_short_term_sentiment: "L6短线连板情绪权重",
  vix_warn_level: "VIX波动率警示线",
  vix_high_level: "VIX高危控仓警戒线",
  macro_cap_penalty_scale: "宏观风险仓位折扣力度",
  // 域 6：左右侧趋势评估
  w_left_drawdown: "左侧深跌赔率权重",
  w_left_oversold: "左侧RSI超卖权重",
  w_left_shrink: "左侧地量缩量权重",
  w_left_support: "左侧支撑承接权重",
  w_left_valuation: "左侧估值安全垫权重",
  knife_ret_5d_trigger: "防接飞刀5日急跌触发线(%)",
  knife_ma20_slope_trigger: "防接飞刀MA20斜率线(%)",
  right_atr_stop_mult: "右侧趋势ATR止损倍数",
  // 域 7：个股作战卡与体检
  default_stop_loss_pct: "默认结构硬止损上限(%)",
  trailing_trigger_pct: "移动止盈启动浮盈门槛(%)",
  trailing_drawdown_pct: "浮盈回撤止盈幅度(%)",
  atr_stop_multiplier: "ATR动态止损倍数",
  lhb_dump_checklist_warn_prob: "体检龙虎榜防砸黄灯概率",
  lhb_dump_checklist_block_prob: "体检龙虎榜高危拦截概率",
  max_single_position_pct: "单票建议仓位上限(%)",
  checklist_min_readiness: "买前体检放行最低就绪分",
  // 域 8：AI 多空辩论与反思准则
  w_technical: "技术结构分析师权重",
  w_capital_lhb: "资金与龙虎榜分析师权重",
  w_fundamental: "基本面与估值分析师权重",
  w_macro_cycle: "宏观与指数周期权重",
  w_bear_risk_audit: "空头风控与证伪审计权重",
  regime_playbook_hint: "当前周期AI行动纲领",
  evolution_guidelines: "历史错题演化审校准则",
  // 域 9：多因子选股模型权重（AEE v5.0 RankIC 闭环演化）
  w_momentum_rps: "动量强度 RPS 因子权重",
  w_capital_flow: "主力与北向资金流因子权重",
  w_trend_quality: "趋势均线结构质量权重",
  w_valuation_quality: "估值与ROE质量安全垫权重",
  w_low_volatility: "低波防御与回撤控制权重",
};

function labelPolicyField(name: string): string {
  return POLICY_FIELD_CN[name] ? `${POLICY_FIELD_CN[name]} (${name})` : name;
}

type StudioTab = "overview" | "decisions" | "proposals" | "policies" | "lhb";

const REGIME_OPTIONS: Array<{ value: EvolutionRegimeCode; label: string }> = [
  { value: "ALL", label: "全局基准" },
  { value: "HOT_SPECULATION", label: "情绪主升" },
  { value: "TREND_BULL", label: "指数趋势牛" },
  { value: "ROTATION_FAN", label: "缩量电风扇" },
  { value: "BEAR_DEFENSIVE", label: "退潮防守" },
];

const AUTONOMY_OPTIONS: Array<{ value: EvolutionAutonomyLevel; label: string }> = [
  { value: "lv1_advisory", label: "Lv1 仅建议" },
  { value: "lv2_guarded_semi", label: "Lv2 护栏半自动" },
  { value: "lv3_bounded_auto", label: "Lv3 边界全自动" },
];

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  awaiting_approval: { label: "待审批", cls: "border-warn/50 text-warn" },
  shadow_running: { label: "影子赛马中", cls: "border-accent/50 text-accent" },
  canary_active: { label: "观察期生效", cls: "border-ok/50 text-ok" },
  stable_active: { label: "稳定生效", cls: "border-ok/50 text-ok" },
  active: { label: "生效中", cls: "border-ok/50 text-ok" },
  canary: { label: "观察期", cls: "border-accent/50 text-accent" },
  needs_review: { label: "灰度待复核", cls: "border-warn/50 text-warn" },
  manual_only: { label: "人工生效 · 未实证", cls: "border-line text-muted" },
  rejected: { label: "已驳回", cls: "border-danger/50 text-danger" },
  rolled_back: { label: "已回滚", cls: "border-danger/50 text-danger" },
  archived: { label: "历史归档", cls: "border-line text-faint" },
};

const HEALTH_BADGE: Record<string, { label: string; cls: string }> = {
  strong: { label: "顺周期强势", cls: "border-up/40 text-up" },
  healthy: { label: "运行稳健", cls: "border-ok/40 text-ok" },
  warning: { label: "温和走弱", cls: "border-warn/40 text-warn" },
  degraded: { label: "显著退化", cls: "border-danger/50 text-danger" },
  insufficient_data: { label: "样本积累中", cls: "border-line text-faint" },
};

const RELATION_LABEL: Record<string, { label: string; cls: string }> = {
  suspected_alliance: { label: "疑似马甲/协同军团", cls: "border-accent/50 text-accent" },
  golden_synergy: { label: "黄金共振组合", cls: "border-up/50 text-up" },
  toxic_pair: { label: "毒药同车预警", cls: "border-danger/50 text-danger" },
  normal_co: { label: "常见共现", cls: "border-line text-faint" },
};

const TRAJECTORY_ACTION_BADGE: Record<string, { label: string; cls: string }> = {
  ADD_POSITION: { label: "分歧加仓", cls: "border-up/40 text-up" },
  LOCK_HOLD: { label: "锁仓格局", cls: "border-accent/40 text-accent" },
  SELL_ON_STRENGTH: { label: "冲高兑现", cls: "border-warn/40 text-warn" },
  INTRADAY_T0: { label: "高频做T", cls: "border-line text-muted" },
  DUMP_OPEN: { label: "早盘核砸", cls: "border-down/40 text-down" },
  UNOBSERVED_CENSORED: { label: "次日未再上榜", cls: "border-line text-faint" },
};

const REGIME_SHORT_LABEL: Record<string, string> = {
  ALL: "全周期",
  HOT_SPECULATION: "情绪主升",
  TREND_BULL: "指数趋势牛",
  ROTATION_FAN: "缩量电风扇",
  BEAR_DEFENSIVE: "退潮防守",
};

function FiveStateBar({ probs, compact = false }: { probs: LhbActionProbs; compact?: boolean }) {
  const pct = (v: number) => `${Math.max(0, Math.min(100, v * 100)).toFixed(0)}%`;
  return (
    <div className="w-full">
      <div className={`flex w-full overflow-hidden rounded-xs bg-raised ${compact ? "h-1.5" : "h-2"}`}>
        <div
          title={`分歧加仓 ${pct(probs.add_position)}`}
          style={{ width: `${probs.add_position * 100}%`, backgroundColor: "var(--color-up)" }}
        />
        <div
          title={`锁仓格局 ${pct(probs.lock_hold)}`}
          style={{ width: `${probs.lock_hold * 100}%`, backgroundColor: "var(--color-accent)" }}
        />
        <div
          title={`冲高兑现 ${pct(probs.sell_on_strength)}`}
          style={{ width: `${probs.sell_on_strength * 100}%`, backgroundColor: "var(--color-warn)" }}
        />
        <div
          title={`高频做T ${pct(probs.intraday_t0)}`}
          style={{ width: `${probs.intraday_t0 * 100}%`, backgroundColor: "var(--color-muted)" }}
        />
        <div
          title={`早盘核砸 ${pct(probs.dump_open)}`}
          style={{ width: `${probs.dump_open * 100}%`, backgroundColor: "var(--color-down)" }}
        />
      </div>
      {!compact && (
        <div className="num mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-2xs text-faint">
          <span className="text-up">加仓 {pct(probs.add_position)}</span>
          <span className="text-accent">格局 {pct(probs.lock_hold)}</span>
          <span className="text-warn">兑现 {pct(probs.sell_on_strength)}</span>
          <span className="text-muted">做T {pct(probs.intraday_t0)}</span>
          <span className="text-down">核砸 {pct(probs.dump_open)}</span>
        </div>
      )}
    </div>
  );
}

export { POLICY_FIELD_CN, labelPolicyField, type StudioTab, REGIME_OPTIONS, AUTONOMY_OPTIONS, STATUS_BADGE, HEALTH_BADGE, RELATION_LABEL, TRAJECTORY_ACTION_BADGE, REGIME_SHORT_LABEL, FiveStateBar };

export function useEvolutionStudioPageState() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [tab, setTab] = useState<StudioTab>("overview");
  const [proposalFilter, setProposalFilter] = useState<string>("all");
  const [rejectDraft, setRejectDraft] = useState<Record<string, string>>({});
  const [shadowLogProposalId, setShadowLogProposalId] = useState<string | null>(null);
  const [pendingLv3Confirm, setPendingLv3Confirm] = useState(false);

  // 策略矩阵在线调参状态
  const [policyRegime, setPolicyRegime] = useState<EvolutionRegimeCode>("ALL");
  const [selectedDomain, setSelectedDomain] = useState<string>("intraday.strategy_matrix");
  const [patchDraft, setPatchDraft] = useState<Record<string, unknown>>({});
  const [draftVersion, setDraftVersion] = useState("");
  const [simResult, setSimResult] = useState<Record<string, unknown> | null>(null);

  // 龙虎榜席位雷达与单股推演状态
  const [seatKeyword, setSeatKeyword] = useState("");
  const [onlyDrifted, setOnlyDrifted] = useState(false);
  const [selectedBranch, setSelectedBranch] = useState<string>("");
  const [forecastSymInput, setForecastSymInput] = useState("");
  const [forecastRes, setForecastRes] = useState<SecuritySearchResolution | null>(null);
  const [stockForecast, setStockForecast] = useState<LhbStockForecast | null>(null);

  const overviewQuery = useQuery({
    queryKey: ["evolution-overview"],
    queryFn: ({ signal }) => api.getEvolutionOverview({ signal }),
    staleTime: 25_000,
  });

  const policyDomainsQuery = useQuery({
    queryKey: ["evolution-policy-domains", policyRegime],
    queryFn: ({ signal }) => api.listPolicyDomains(policyRegime, { signal }),
    enabled: tab === "policies",
    staleTime: 20_000,
  });

  const lhbProfilesQuery = useQuery({
    queryKey: ["evolution-lhb-profiles", seatKeyword, onlyDrifted],
    queryFn: ({ signal }) =>
      api.listLhbSeatDynamicsProfiles(
        { regime: "ALL", only_drifted: onlyDrifted, keyword: seatKeyword, limit: 80 },
        { signal }
      ),
    enabled: tab === "lhb",
    staleTime: 30_000,
  });

  const branchDeepQuery = useQuery<LhbBranchDeepProfileResponse>({
    queryKey: ["evolution-lhb-branch", selectedBranch],
    queryFn: ({ signal }) => api.getLhbBranchDeepProfile(selectedBranch, 25, { signal }),
    enabled: Boolean(selectedBranch) && tab === "lhb",
    staleTime: 30_000,
  });

  const shadowLogsQuery = useQuery({
    queryKey: ["evolution-shadow-logs", shadowLogProposalId],
    queryFn: ({ signal }) => api.listProposalShadowLogs(shadowLogProposalId!, 120, { signal }),
    enabled: Boolean(shadowLogProposalId),
    staleTime: 20_000,
  });

  const refreshAll = () => {
    void queryClient.invalidateQueries({ queryKey: ["evolution-overview"] });
    void queryClient.invalidateQueries({ queryKey: ["evolution-regime"] });
    void queryClient.invalidateQueries({ queryKey: ["evolution-timing-gate-compact"] });
    void queryClient.invalidateQueries({ queryKey: ["intraday-overview"] });
    void queryClient.invalidateQueries({ queryKey: ["evolution-synergy-report"] });
    void queryClient.invalidateQueries({ queryKey: ["evolution-policy-domains"] });
    void queryClient.invalidateQueries({ queryKey: ["evolution-lhb-profiles"] });
    void queryClient.invalidateQueries({ queryKey: ["evolution-decisions-replay"] });
  };

  const governanceMut = useMutation({
    mutationFn: (level: EvolutionAutonomyLevel) =>
      api.updateEvolutionGovernance({ autonomy_level: level }),
    onSuccess: (res) => {
      toast.ok(`自治等级已切换为 ${res.autonomy_level}`);
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "更新自治等级失败"),
  });

  const fastCycleMut = useMutation({
    mutationFn: () => api.triggerFastEvolutionCycle(),
    onSuccess: (res) => {
      const hs = (res as { health_score?: number }).health_score;
      toast.ok(`快环在线自适应完成（健康分 ${hs ?? "-"}）`);
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "快环自适应执行失败"),
  });

  const slowCycleMut = useMutation({
    mutationFn: () => api.triggerSlowEvolutionCycle(true, false),
    onSuccess: (res) => {
      const typed = res as {
        evolved?: boolean;
        deferred_reason?: string | null;
        created_proposals?: unknown[];
      };
      if (typed.evolved === false) {
        toast.info(`时机门控选择暂不进化：${typed.deferred_reason || "当前未满足必要进化时机"}`);
      } else {
        const cnt = Array.isArray(typed.created_proposals) ? typed.created_proposals.length : 0;
        toast.ok(`慢环靶向深度进化完成，新增 ${cnt} 条待审提案`);
      }
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "慢环进化执行失败"),
  });

  const lhbRebuildMut = useMutation({
    mutationFn: () => api.syncRebuildLhbDynamics({ hydrate_history_days: 2 }),
    onSuccess: ({ sync, hydrate }) => {
      const coverage = `${sync.trade_date} 龙虎榜已同步 ${sync.stocks}/${sync.expected_stocks ?? sync.stocks} 只，${sync.rows} 条席位`;
      const pending = hydrate?.incomplete_dates ?? [];
      if (sync.status === "provider_unavailable" || sync.status === "empty") {
        toast.info(`${sync.trade_date} 暂未取得龙虎榜明细，已用本地数据重算`);
      } else if (sync.status !== "ok" || pending.length) {
        const dates = pending.length ? `，待补采日期 ${pending.join("、")}` : "";
        toast.info(`${coverage}${dates}。未完成的记录将在补采时重试`);
      } else {
        toast.ok(`${coverage}，席位分析已更新`);
      }
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "龙虎榜重算失败"),
  });

  const decideMut = useMutation({
    mutationFn: ({
      proposalId,
      decision,
      feedback,
      shadowDays,
    }: {
      proposalId: string;
      decision: "approve" | "start_shadow" | "reject";
      feedback?: string;
      shadowDays?: number;
    }) => api.decideEvolutionProposal(proposalId, { decision, feedback, shadow_days: shadowDays }),
    onSuccess: (res, variables) => {
      const label =
        res.status === "shadow_running"
          ? `已启动 ${variables.shadowDays ?? 5} 日影子观察`
          : res.status === "canary_active"
            ? "已批准生效并进入观察期"
            : "已驳回并记录治理反馈";
      toast.ok(label);
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "提案操作失败"),
  });

  const rollbackMut = useMutation({
    mutationFn: ({
      domain,
      regime,
      targetVersionId,
    }: {
      domain: string;
      regime: string;
      targetVersionId?: string | null;
    }) =>
      api.rollbackPolicyDomain(domain, {
        regime,
        target_version_id: targetVersionId,
        reason: "进化中心手动一键回滚",
      }),
    onSuccess: (result) => {
      toast.ok(result.status === "canary" ? "已回滚并重新开始灰度观察" : "策略参数已回滚至目标版本");
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "版本回滚失败"),
  });

  // 保留输入中的空行，提交时再清洗，避免输入换行时光标跳回上一条。
  const patch = { ...patchDraft };
  if (Array.isArray(patch.evolution_guidelines)) {
    patch.evolution_guidelines = patch.evolution_guidelines.map((s: string) => s.trim()).filter(Boolean);
  }
  const simulateMut = useMutation({
    mutationFn: () =>
      api.simulatePolicyPatch(selectedDomain, {
        regime: policyRegime,
        patch,
        days: 60,
      }),
    onSuccess: (res) => {
      setSimResult(res);
      const passed = Boolean(res.gate1_passed && res.gate2_passed);
      if (passed && needsReplayEvidence(res)) {
        toast.info(String(res.verdict || "缺少样本外证据，仅通过安全检查"));
      } else if (passed) {
        toast.ok("Gate 1 + Gate 2 沙箱盲测通过");
      } else {
        toast.error(String(res.verdict || "沙箱校验未通过"));
      }
    },
    onError: (e: Error) => toast.error(e.message || "沙箱仿真失败"),
  });

  const createPropMut = useMutation({
    mutationFn: () =>
      api.createEvolutionProposal({
        domain: selectedDomain,
        regime: policyRegime,
        patch,
        title: `手动调优 [${selectedDomain} / ${policyRegime}]`,
        diagnosis_md: "用户在 AI 进化中心参数矩阵提交的调整，验证结果见沙箱记录。",
        risk_level: "medium",
      }),
    onSuccess: (result) => {
      if (result.status === "rejected") {
        const evidence = result.simulation ?? result.backtest_evidence;
        setSimResult(evidence ?? null);
        toast.error(String(evidence?.verdict || "参数未通过沙箱校验，提案已拦截"));
        refreshAll();
        return;
      }
      toast.ok("已创建进化提案，请在提案收件箱中启动影子赛马或批准");
      setPatchDraft({});
      setSimResult(null);
      setTab("proposals");
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "创建提案失败"),
  });

  const adoptDarkhorseMut = useMutation({
    mutationFn: (p: { branch_name: string; suggested_category?: string; suggested_label?: string }) =>
      api.upsertLhbBranchLabel({
        branch_keyword: p.branch_name.slice(0, 24),
        seat_category:
          (p.suggested_category as "locked_hot_money" | "pioneer_hot_money" | "quant_hf") ||
          "locked_hot_money",
        seat_label: p.suggested_label || "新晋高胜率游资",
        note: "由 AI 进化中心龙虎榜动力学雷达自动发现并采纳",
      }),
    onSuccess: () => {
      toast.ok("已将新晋黑马席位写入动态席位标签库");
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message || "采纳席位失败"),
  });

  const forecastMut = useMutation({
    mutationFn: (sym: string) => api.getStockLhbForecast(sym.trim()),
    onSuccess: (res) => {
      setStockForecast(res);
      if (!res.has_lhb_data) {
        toast.info(`${res.symbol} 近期暂无本地龙虎榜上榜记录，可先点击右上角同步龙虎榜`);
      }
    },
    onError: (e: Error) => toast.error(e.message || "查询个股席位推演失败"),
  });

  const ov = overviewQuery.data;

  const activeDomainCatalog: PolicyDomainCatalogItem[] = useMemo(() => {
    return policyDomainsQuery.data?.items ?? (ov?.governance.current_regime === policyRegime ? ov.domains : []);
  }, [policyDomainsQuery.data, ov, policyRegime]);

  const currentDomainObj = useMemo(
    () => activeDomainCatalog.find((d) => d.domain === selectedDomain) ?? activeDomainCatalog[0],
    [activeDomainCatalog, selectedDomain]
  );
  const hasDraft = Object.keys(patchDraft).length > 0;
  const staleDraft = hasDraft && draftVersion !== currentDomainObj?.version_id;
  const policyBusy = simulateMut.isPending || createPropMut.isPending || rollbackMut.isPending;
  const canSubmit = hasDraft && !staleDraft && !policyBusy
    && !(Array.isArray(patch.evolution_guidelines) && patch.evolution_guidelines.length > 12)
    && !Object.values(patch.multipliers ?? {}).includes("")
    && !currentDomainObj?.fields.some((f) => ["number", "integer"].includes(f.type) && patch[f.name] === "");

  const changePolicyField = (field: PolicyFieldMeta, value: unknown) => {
    setSimResult(null);
    setDraftVersion(currentDomainObj?.version_id ?? "");
    setPatchDraft((prev) => {
      const next = { ...prev, [field.name]: value };
      if (value === undefined || JSON.stringify(value) === JSON.stringify(field.current)) {
        delete next[field.name];
      }
      return next;
    });
  };

  const filteredProposals: EvolutionProposalItem[] = useMemo(() => {
    const list = ov?.proposals ?? [];
    if (proposalFilter === "all") return list;
    return list.filter((p) => p.status === proposalFilter);
  }, [ov, proposalFilter]);
  return { navigate, tab, setTab, proposalFilter, setProposalFilter, rejectDraft, setRejectDraft,
    shadowLogProposalId, setShadowLogProposalId, pendingLv3Confirm, setPendingLv3Confirm,
    policyRegime, setPolicyRegime, setSelectedDomain, patchDraft, setPatchDraft, simResult,
    changePolicyField, hasDraft, staleDraft, policyBusy, canSubmit,
    setSimResult, seatKeyword, setSeatKeyword, onlyDrifted, setOnlyDrifted, selectedBranch,
    setSelectedBranch, forecastSymInput, setForecastSymInput, forecastRes, setForecastRes,
    stockForecast, overviewQuery, lhbProfilesQuery, branchDeepQuery, shadowLogsQuery, refreshAll,
    governanceMut, fastCycleMut, slowCycleMut, lhbRebuildMut, decideMut, rollbackMut, simulateMut,
    createPropMut, adoptDarkhorseMut, forecastMut, ov, activeDomainCatalog, currentDomainObj,
    filteredProposals,
  } as const;
}
