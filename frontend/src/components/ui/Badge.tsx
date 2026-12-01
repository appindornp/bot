import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type Tone = "neutral" | "accent" | "success" | "warning" | "danger";

const TONES: Record<Tone, string> = {
  neutral: "bg-surface-2 text-fg-muted border border-border",
  accent: "bg-accent-subtle text-accent border border-accent-border",
  success: "bg-success-subtle text-success-text border border-transparent",
  warning: "bg-warning-subtle text-warning-text border border-transparent",
  danger: "bg-danger-subtle text-danger-text border border-transparent",
};

export default function Badge({
  tone = "neutral",
  dot = false,
  icon,
  children,
  className = "",
}: {
  tone?: Tone;
  dot?: boolean;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-semibold tracking-tight",
        TONES[tone],
        className,
      )}
    >
      {dot && <span className="h-1.5 w-1.5 rounded-full bg-current" />}
      {icon}
      {children}
    </span>
  );
}
