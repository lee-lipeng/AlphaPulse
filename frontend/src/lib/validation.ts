/**
 * A 股业务规则与表单输入校验工具：
 * - 区分阻断性错误（errors，禁止提交）与风险提醒（warnings，允许提交但醒目提示）。
 */

const SYMBOL_RE = /^\d{6}(\.(SH|SZ|BJ))?$/i;

export function validateSymbolCode(raw: string): string | null {
  const s = raw.trim();
  if (!s) return "请通过代码 / 名称 / 拼音选择有效证券";
  if (!SYMBOL_RE.test(s)) return "请从下拉列表选择有效证券，或输入 6 位代码（如 600519）";
  return null;
}

export interface PositionValidation {
  errors: {
    symbol?: string;
    shares?: string;
    cost?: string;
    stop?: string;
  };
  warnings: string[];
  hasError: boolean;
}

export function validatePositionInput(input: {
  symbol: string;
  shares: string;
  cost: string;
  stop: string;
}): PositionValidation {
  const errors: PositionValidation["errors"] = {};
  const warnings: string[] = [];

  const symErr = validateSymbolCode(input.symbol);
  if (symErr) errors.symbol = symErr;

  const sharesNum = Number(input.shares.trim());
  if (!input.shares.trim() || !Number.isInteger(sharesNum) || sharesNum <= 0) {
    errors.shares = "股数须为正整数";
  } else {
    const code6 = input.symbol.trim().slice(0, 6);
    if (code6.startsWith("688") && sharesNum < 200) {
      warnings.push("科创板单笔申报通常不低于 200 股");
    } else if (sharesNum % 100 !== 0) {
      warnings.push("A 股买入手数通常为 100 股整数倍（零股卖出除外）");
    }
  }

  const costNum = Number(input.cost.trim());
  if (!input.cost.trim() || !Number.isFinite(costNum) || costNum <= 0) {
    errors.cost = "成本价须大于 0";
  }

  if (input.stop.trim() !== "") {
    const stopNum = Number(input.stop.trim());
    if (!Number.isFinite(stopNum) || stopNum <= 0) {
      errors.stop = "止损价须大于 0";
    } else if (Number.isFinite(costNum) && costNum > 0 && stopNum >= costNum) {
      warnings.push("预设止损价高于或等于成本均价（属保护性移动止盈位）");
    }
  }

  return {
    errors,
    warnings,
    hasError: Object.keys(errors).length > 0,
  };
}

export function validatePriceAlertInput(input: {
  above: string;
  below: string;
  currentPrice?: number | null;
}): { error: string | null; warning: string | null } {
  const aTrim = input.above.trim();
  const bTrim = input.below.trim();
  const aboveVal = aTrim ? Number(aTrim) : null;
  const belowVal = bTrim ? Number(bTrim) : null;

  if (
    (aboveVal !== null && (!Number.isFinite(aboveVal) || aboveVal <= 0)) ||
    (belowVal !== null && (!Number.isFinite(belowVal) || belowVal <= 0))
  ) {
    return { error: "预警价格须为大于 0 的有效数字", warning: null };
  }
  if (aboveVal !== null && belowVal !== null && aboveVal <= belowVal) {
    return { error: "上破预警价必须高于下穿止损价", warning: null };
  }

  const px = input.currentPrice;
  if (px != null && px > 0) {
    if (aboveVal !== null && aboveVal <= px) {
      return { error: null, warning: `现价 ${px} 已高于或等于上破价，保存后将在盘中立即触发` };
    }
    if (belowVal !== null && belowVal >= px) {
      return { error: null, warning: `现价 ${px} 已低于或等于下穿价，保存后将在盘中立即触发` };
    }
  }

  return { error: null, warning: null };
}

export function validateSizerInput(input: {
  capital: string;
  riskPct: string;
  entry: string;
  stop: string;
  target: string;
}): string | null {
  const cap = Number(input.capital);
  const risk = Number(input.riskPct);
  const entry = Number(input.entry);
  const stop = Number(input.stop);
  const target = input.target.trim() ? Number(input.target) : null;

  if (!Number.isFinite(cap) || cap <= 0) return "总本金须大于 0";
  if (!Number.isFinite(risk) || risk <= 0 || risk > 20) return "单笔风险比例建议在 0.1% ~ 20% 之间";
  if (!Number.isFinite(entry) || entry <= 0) return "计划买入价须大于 0";
  if (!Number.isFinite(stop) || stop <= 0) return "硬止损价须大于 0";
  if (stop >= entry) return "多头以损定仓要求止损价低于买入价";
  if (target !== null && (!Number.isFinite(target) || target <= entry)) {
    return "目标止盈价须高于计划买入价";
  }
  return null;
}
