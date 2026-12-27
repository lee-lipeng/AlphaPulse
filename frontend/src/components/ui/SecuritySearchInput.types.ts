import type { SecuritySearchItem } from "../../types/market";

export type SecuritySearchMode = "strict" | "wildcard" | "hybrid";

export interface SecuritySearchResolution {
  /** 当前输入框原始文本（已去首尾空白） */
  raw: string;
  /** 选定或唯一命中的证券对象；若为直输代码/通配符/自由文本则为 null */
  item: SecuritySearchItem | null;
  /** 可提交的证券代码（或 wildcard/hybrid 下的有效值）；未决时为 null */
  symbol: string | null;
  /** 是否为证券目录外直输的合法 6 位代码 */
  isDirectCode: boolean;
  /** 是否正在输入法组合 */
  composing: boolean;
  /** 是否正在检索 */
  isFetching: boolean;
  /** 是否存在多个匹配项需用户消歧（如 000001 同时命中上证指数与平安银行） */
  ambiguous: boolean;
  /** 当前状态是否满足提交条件 */
  canSubmit: boolean;
}

export interface SecuritySearchInputProps {
  /** 绑定的证券代码（或 wildcard/hybrid 下的值） */
  value: string;
  /** 当解析出的有效值变化时回调 */
  onChange: (value: string, item?: SecuritySearchItem | null) => void;
  /** 用户通过点击或键盘明确选中下拉列表某项时的回调 */
  onSelect?: (item: SecuritySearchItem) => void;
  /** 实时输出完整解析状态，供父表单控制提交按钮禁用态或获取名称 */
  onResolutionChange?: (resolution: SecuritySearchResolution) => void;
  /** 检索与值校验模式，默认 strict */
  mode?: SecuritySearchMode;
  /** 选中后输入框内展示格式，默认 "name_symbol" ("贵州茅台 · 600519.SH") */
  displayFormat?: "name_symbol" | "symbol";
  /** 选中下拉项后是否自动清空输入（适用于点选即添加的场景），默认 false */
  clearOnSelect?: boolean;
  /** 是否在输入框左侧显示搜索图标 */
  showSearchIcon?: boolean;
  /** 下拉面板优先对齐边，避免靠右输入框溢出视口 */
  dropdownAlign?: "left" | "right";
  /** 输入框尺寸 */
  controlSize?: "md" | "sm";
  /** 外层容器 className（用于设置宽度、flex-1、grid 列宽等） */
  className?: string;
  /** 透传给内部 Input 的 className */
  inputClassName?: string;
  /** 目录未命中但为合法 6 位代码时的提示语 */
  directCodeHint?: string;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
  invalid?: boolean;
  autoFocus?: boolean;
  ariaLabel?: string;
  onBlur?: () => void;
}
