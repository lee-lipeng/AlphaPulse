/**
 * 终端交易动线导航配置与 G 序列快捷键映射表（v4.0）：
 * - 默认落地页 `/`（行情首页）置于首位，修正首页与导航首位错位；
 * - 底部系统运维工具收拢至侧栏页脚，降低主列表视觉压迫。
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
  Globe,
  Landmark,
  LayoutDashboard,
  Newspaper,
  Radar,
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
  /** 是否作为底部运维快捷入口展示 */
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
          label: "行情首页",
          icon: LayoutDashboard,
          keywords: "overview 首页 行情 市场 全景 大盘 指数 自选 持仓 盯盘",
          chordKey: "O",
        },
        {
          id: "intraday",
          to: "/intraday",
          label: "盘中机会",
          icon: Crosshair,
          keywords: "intraday 盘中 机会 策略 套利 弱转强 vwap 首阴 尾盘 封单 做t",
          chordKey: "X",
        },
        {
          id: "auction",
          to: "/auction",
          label: "集合竞价",
          icon: Activity,
          keywords: "auction 集合竞价 早盘 弱转强 抢筹 核按钮 盘前",
          chordKey: "A",
        },
        {
          id: "anomaly",
          to: "/anomaly",
          label: "资金异动",
          icon: Flame,
          keywords: "anomaly 异动 主力 资金 流向 火箭 板块共振",
          chordKey: "M",
        },
        {
          id: "linkage",
          to: "/linkage",
          label: "短线联动",
          icon: Radar,
          keywords: "linkage 联动 分时 对比 前排 中军 20cm 补涨 诱多 出货 进攻 退潮 跷跷板 电风扇 人气",
          chordKey: "L",
        },
        {
          id: "sentiment",
          to: "/sentiment",
          label: "涨停连板",
          icon: TrendingUp,
          keywords: "sentiment 连板 天梯 涨停 炸板 情绪 龙虎榜",
          chordKey: "S",
        },
      ],
    },
    {
      groupLabel: "个股与板块",
      items: [
        {
          id: "technical",
          to: `/technical/${encodeURIComponent(lastSymbol)}`,
          label: "个股分析",
          icon: BarChart3,
          keywords: "technical kline 个股 分析 k线 筹码 技术 诊股 相似走势",
          chordKey: "T",
        },
        {
          id: "trend",
          to: "/trend",
          label: "趋势与板块",
          icon: Compass,
          keywords: "trend 趋势 板块 左侧 右侧 市场宽度 风格轮动 止损 rrg",
          chordKey: "D",
        },
        {
          id: "global-macro",
          to: "/global-macro",
          label: "全球宏观",
          icon: Globe,
          keywords: "global macro 全球 宏观 美联储 流动性 央行 利率 周期 四象限 美元 资金流 投委会 黑天鹅",
          chordKey: "W",
        },
        {
          id: "national",
          to: "/national-etf",
          label: "ETF与国家队",
          icon: Landmark,
          keywords: "etf 国家队 汇金 证金 宽基 份额 护盘 可转债 轮动",
          chordKey: "E",
        },
        {
          id: "options",
          to: "/options",
          label: "期权与期指",
          icon: Scale,
          keywords: "options 期权 期指 股票期权 多空单 机构 中金所 中信 pcr qvix 痛点 gamma 龙虎榜",
          chordKey: "Q",
        },
        {
          id: "news",
          to: "/news",
          label: "资讯与公告",
          icon: Newspaper,
          keywords: "news 资讯 消息 公告 电报 财联社 金十 快讯",
          chordKey: "N",
        },
      ],
    },
    {
      groupLabel: "选股与复盘",
      items: [
        {
          id: "screener",
          to: "/screener",
          label: "条件选股",
          icon: SlidersHorizontal,
          keywords: "screener 选股 条件 策略 因子 dsl 回测 扫描",
          chordKey: "F",
        },
        {
          id: "agents",
          to: "/agents",
          label: "AI 深度研报",
          icon: Bot,
          keywords: "agents ai 研报 多角色 多空 辩论 智能体 mcp",
          chordKey: "I",
        },
        {
          id: "review",
          to: "/review",
          label: "每日复盘",
          icon: ClipboardCheck,
          keywords: "review 复盘 笔记 日志 错题本 盈亏日历 飞书简报",
          chordKey: "V",
        },
      ],
    },
    {
      groupLabel: "系统设置",
      items: [
        {
          id: "notifications",
          to: "/notifications",
          label: "预警与推送",
          icon: Bell,
          keywords: "notify 推送 预警 提醒 通知 飞书 微信 钉钉 邮箱 定时",
          chordKey: "P",
          footer: true,
        },
        {
          id: "settings",
          to: "/settings",
          label: "系统设置",
          icon: Settings,
          keywords: "settings 系统 设置 配置 magpie litellm 模型 扶摇 插件 诊断 密度",
          chordKey: "C",
          footer: true,
        },
      ],
    },
  ];
}
