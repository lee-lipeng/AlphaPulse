/**
 * 终端四维交易动线导航配置与 G 序列快捷键映射表。
 */

import {
  Activity,
  BarChart3,
  Bell,
  Bot,
  ClipboardCheck,
  Compass,
  Crosshair,
  Flame,
  Landmark,
  LayoutDashboard,
  Newspaper,
  Scale,
  Settings,
  SlidersHorizontal,
  TrendingUp,
} from "lucide-react";

export interface NavItem {
  id: string;
  to: string;
  label: string;
  icon: typeof LayoutDashboard;
  keywords: string;
  /** G + 单键序列快捷键字母（大写） */
  chordKey: string;
}

export interface NavGroup {
  groupLabel: string;
  items: NavItem[];
}

export function buildNavGroups(lastSymbol: string): NavGroup[] {
  return [
    {
      groupLabel: "盘中盯盘",
      items: [
        {
          id: "intraday",
          to: "/intraday",
          label: "盘中实战策略",
          icon: Crosshair,
          keywords: "intraday 盘中 策略 闸门 套利 弱转强 vwap 首阴 尾盘 封单 做t",
          chordKey: "X",
        },
        {
          id: "overview",
          to: "/",
          label: "市场全景",
          icon: LayoutDashboard,
          keywords: "overview 市场 全景 大盘 指数 自选 盯盘",
          chordKey: "O",
        },
        {
          id: "auction",
          to: "/auction",
          label: "集合竞价",
          icon: Activity,
          keywords: "auction 集合竞价 早盘 弱转强 抢筹 核按钮",
          chordKey: "A",
        },
        {
          id: "anomaly",
          to: "/anomaly",
          label: "异动与资金",
          icon: Flame,
          keywords: "anomaly 异动 主力 资金 流向 火箭 板块共振",
          chordKey: "M",
        },
        {
          id: "sentiment",
          to: "/sentiment",
          label: "连板与情绪",
          icon: TrendingUp,
          keywords: "sentiment 连板 天梯 涨停 炸板 情绪 龙虎榜",
          chordKey: "S",
        },
      ],
    },
    {
      groupLabel: "深度投研",
      items: [
        {
          id: "trend",
          to: "/trend",
          label: "趋势与左右侧",
          icon: Compass,
          keywords: "trend 趋势 左侧 右侧 市场宽度 风格轮动 止损",
          chordKey: "D",
        },
        {
          id: "national",
          to: "/national-etf",
          label: "国家队与宽基",
          icon: Landmark,
          keywords: "etf 国家队 汇金 证金 宽基 份额 护盘",
          chordKey: "E",
        },
        {
          id: "options",
          to: "/options",
          label: "期权与机构多空",
          icon: Scale,
          keywords: "options 期权 股票期权 多空单 机构 中金所 中信 pcr qvix 痛点 gamma 龙虎榜",
          chordKey: "Q",
        },
        {
          id: "news",
          to: "/news",
          label: "消息与公告",
          icon: Newspaper,
          keywords: "news 消息 电报 财联社 金十 扶摇 快讯 催化",
          chordKey: "N",
        },
        {
          id: "technical",
          to: `/technical/${encodeURIComponent(lastSymbol)}`,
          label: "个股分析",
          icon: BarChart3,
          keywords: "technical kline 个股 k线 筹码 技术 诊股",
          chordKey: "T",
        },
      ],
    },
    {
      groupLabel: "策略与复盘",
      items: [
        {
          id: "screener",
          to: "/screener",
          label: "策略选股工厂",
          icon: SlidersHorizontal,
          keywords: "screener 选股 策略 因子 dsl 回测 扫描",
          chordKey: "F",
        },
        {
          id: "agents",
          to: "/agents",
          label: "多角色投研",
          icon: Bot,
          keywords: "agents 多角色 多空 辩论 智能体 mcp",
          chordKey: "I",
        },
        {
          id: "review",
          to: "/review",
          label: "每日复盘",
          icon: ClipboardCheck,
          keywords: "review 复盘 笔记 日志 错题本 飞书简报",
          chordKey: "V",
        },
      ],
    },
    {
      groupLabel: "终端运维",
      items: [
        {
          id: "notifications",
          to: "/notifications",
          label: "推送通道",
          icon: Bell,
          keywords: "notify 推送 通知 飞书 微信 钉钉 邮箱 定时",
          chordKey: "P",
        },
        {
          id: "settings",
          to: "/settings",
          label: "系统配置",
          icon: Settings,
          keywords: "settings 系统 配置 magpie litellm 模型 扶摇 插件 密度",
          chordKey: "C",
        },
      ],
    },
  ];
}
