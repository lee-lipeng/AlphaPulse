/**
 * 表单字段与输入控件族：
 * - Field：统一标签、提示、非阻断警告与错误文案展示；
 * - Input / Select：映射 .input / .select 标尺令牌并支持 aria-invalid 错误边框；
 * - NumberInput：支持 ↑/↓ 键按 step 微调与失焦数值精度归一化；
 * - SecretInput：Webhook / API Key 默认掩码展示与一键显隐切换。
 */

import {
  forwardRef,
  useId,
  useState,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";
import { Eye, EyeOff } from "lucide-react";

export interface FieldProps {
  label?: ReactNode;
  htmlFor?: string;
  hint?: ReactNode;
  warn?: ReactNode;
  error?: ReactNode;
  className?: string;
  children: ReactNode;
}

export function Field({
  label,
  htmlFor,
  hint,
  warn,
  error,
  className = "",
  children,
}: FieldProps) {
  return (
    <div className={className}>
      {label && (
        <label htmlFor={htmlFor} className="label">
          {label}
        </label>
      )}
      {children}
      {error ? (
        <div role="alert" className="field-error">
          {error}
        </div>
      ) : warn ? (
        <div className="field-warn">{warn}</div>
      ) : hint ? (
        <div className="hint">{hint}</div>
      ) : null}
    </div>
  );
}

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "size"> {
  controlSize?: "md" | "sm";
  invalid?: boolean;
  mono?: boolean;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { controlSize = "md", invalid = false, mono = false, className = "", ...rest },
  ref
) {
  return (
    <input
      ref={ref}
      aria-invalid={invalid || undefined}
      className={`input ${controlSize === "sm" ? "input-sm" : ""} ${mono ? "num" : ""} ${className}`.trim()}
      {...rest}
    />
  );
});

export interface NumberInputProps
  extends Omit<InputProps, "type" | "value" | "onChange"> {
  value: string;
  onChange: (next: string) => void;
  step?: number;
  min?: number;
  max?: number;
  precision?: number;
}

export const NumberInput = forwardRef<HTMLInputElement, NumberInputProps>(function NumberInput(
  {
    value,
    onChange,
    step = 1,
    min,
    max,
    precision,
    onKeyDown,
    onBlur,
    ...rest
  },
  ref
) {
  const clamp = (num: number) => {
    let next = num;
    if (min !== undefined && next < min) next = min;
    if (max !== undefined && next > max) next = max;
    return next;
  };

  const formatNum = (num: number) =>
    precision !== undefined ? num.toFixed(precision) : String(Number(num.toFixed(6)));

  return (
    <Input
      ref={ref}
      mono
      inputMode="decimal"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "ArrowUp" || e.key === "ArrowDown") {
          e.preventDefault();
          const cur = Number(value);
          const base = Number.isFinite(cur) && value.trim() !== "" ? cur : min ?? 0;
          const delta = e.key === "ArrowUp" ? step : -step;
          onChange(formatNum(clamp(base + delta)));
        }
        onKeyDown?.(e);
      }}
      onBlur={(e) => {
        const trimmed = value.trim();
        if (trimmed !== "") {
          const parsed = Number(trimmed);
          if (Number.isFinite(parsed)) {
            onChange(formatNum(clamp(parsed)));
          }
        }
        onBlur?.(e);
      }}
      {...rest}
    />
  );
});

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "size"> {
  controlSize?: "md" | "sm";
  invalid?: boolean;
}

export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  { controlSize = "md", invalid = false, className = "", children, ...rest },
  ref
) {
  return (
    <select
      ref={ref}
      aria-invalid={invalid || undefined}
      className={`select appearance-none ${controlSize === "sm" ? "select-sm" : ""} ${className}`.trim()}
      {...rest}
    >
      {children}
    </select>
  );
});

export interface SecretInputProps extends Omit<InputProps, "type"> {
  toggleLabel?: string;
}

export const SecretInput = forwardRef<HTMLInputElement, SecretInputProps>(function SecretInput(
  { controlSize = "md", className = "", id, toggleLabel = "切换密钥可见性", ...rest },
  ref
) {
  const [revealed, setRevealed] = useState(false);
  const autoId = useId();
  const resolvedId = id || autoId;

  return (
    <div className="relative flex items-center">
      <Input
        ref={ref}
        id={resolvedId}
        mono
        controlSize={controlSize}
        type={revealed ? "text" : "password"}
        className={`pr-7 ${className}`}
        {...rest}
      />
      <button
        type="button"
        onClick={() => setRevealed((v) => !v)}
        aria-label={toggleLabel}
        title={revealed ? "隐藏内容" : "显示内容"}
        className="absolute right-1.5 inline-flex h-5 w-5 items-center justify-center rounded-[2px] text-faint transition-colors hover:text-fg-strong"
      >
        {revealed ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
      </button>
    </div>
  );
});
