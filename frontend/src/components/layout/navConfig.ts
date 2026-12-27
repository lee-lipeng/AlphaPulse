/**
 * 终端交易动线导航配置与 G 序列快捷键映射表（v6.0 Fey Atelier 悬浮灵动岛版）：
 * - 为顶部悬浮灵动导航岛提供 2-3 字精简短标签（shortLabel），9 大核心工作台在 1280px+ 屏宽一行舒展居中；
 * - 全部历史路由均在 App.tsx 保留自动重定向，保证书签与桌面端托盘菜单零断链。
 */

import {
  BarChart3,
  Bot,
  ClipboardCheck,
  Compass,
  Crosshair,
  Flame,
  Globe,
  LayoutDashboard,
  Settings,
  SlidersHorizontal,
} from "lucide-react";

export interface NavItem {
  id: string;
  to: string;
  label: string;
  /** 顶部悬浮灵动导航岛用的精简短标签 */
  shortLabel: string;
  icon: typeof LayoutDashboard;
  keywords: string;
  /** G + 单键序列快捷键字母（大写） */
  chordKey: string;
  /** 是否收束为右侧齿轮入口（系统中心） */
  footer?: boolean;
}

export interface NavGroup {
  groupLabel: string;
  items: NavItem[];
}

export function buildNavGroups(lastSymbol: string): NavGroup[] {
  return [
    {
      groupLabel: "实时看盘",
      items: [
        {
          id: "overview",
          to: "/",
          label: "市场总览",
          shortLabel: "市场总览",
          icon: LayoutDashboard,
          keywords: "overview 首页 行情 市场 全景 大盘 指数 自选 持仓 盯盘",
          chordKey: "O",
        },
        {
          id: "battle",
          to: "/battle",
          label: "盘中实战室",
          shortLabel: "盘中实战",
          icon: Crosshair,
          keywords: "battle intraday auction monitor 盘中 机会 实战 策略 集合竞价 弱转强 多股 盯盘墙 分时",
          chordKey: "B",
        },
        {
          id: "short-term",
          to: "/short-term",
          label: "短线情绪与联动",
          shortLabel: "短线情绪",
          icon: Flame,
          keywords: "sentiment linkage anomaly 连板 天梯 涨停 炸板 情绪 龙虎榜 板块 联动 资金 异动",
          chordKey: "S",
        },
      ],
    },
    {
      groupLabel: "深度投研",
      items: [
        {
          id: "technical",
          to: `/stock/${encodeURIComponent(lastSymbol)}`,
          label: "个股分析",
          shortLabel: "个股分析",
          icon: BarChart3,
          keywords: "stock technical kline 个股 分析 k线 筹码 技术 诊股 相似走势 作战卡",
          chordKey: "T",
        },
        {
          id: "markets",
          to: "/markets",
          label: "趋势 · ETF · 期权",
          shortLabel: "趋势ETF",
          icon: Compass,
          keywords: "markets trend etf options 趋势 板块 rrg 左右侧 国家队 宽基 期权 期指 中金所 可转债",
          chordKey: "M",
        },
        {
          id: "macro",
          to: "/macro",
          label: "全球宏观与资讯",
          shortLabel: "宏观资讯",
          icon: Globe,
          keywords: "macro global news 全球 宏观 美联储 流动性 利率 四象限 资讯 公告 电报 财联社 金十",
          chordKey: "W",
        },
        {
          id: "screener",
          to: "/screener",
          label: "选股与回测",
          shortLabel: "选股回测",
          icon: SlidersHorizontal,
          keywords: "screener backtest 选股 条件 策略 因子 dsl 回测 扫描",
          chordKey: "F",
        },
      ],
    },
    {
      groupLabel: "复盘与 AI",
      items: [
        {
          id: "review",
          to: "/review",
          label: "复盘与进化",
          shortLabel: "复盘进化",
          icon: ClipboardCheck,
          keywords: "review evolution 复盘 笔记 错题本 作战计划 自进化 策略参数 周期 影子赛马 龙虎榜 席位五态",
          chordKey: "V",
        },
        {
          id: "agents",
          to: "/research-ai",
          label: "AI 深度研报",
          shortLabel: "AI研报",
          icon: Bot,
          keywords: "agents ai 研报 多角色 多空 辩论 智能体 交叉质询",
          chordKey: "I",
        },
      ],
    },
    {
      groupLabel: "系统设置",
      items: [
        {
          id: "settings",
          to: "/settings",
          label: "系统与集成中心",
          shortLabel: "设置",
          icon: Settings,
          keywords: "settings notify mcp 系统 设置 预警 推送 飞书 配置 运行时 调度 模型 插件 开放接口",
          chordKey: "C",
          footer: true,
        },
      ],
    },
  ];
}
