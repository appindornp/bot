import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { CheckCircleIcon, AlertIcon } from "@/components/ui/icons";

export default function Alert({
  kind,
  children,
  className = "",
}: {
  kind: "success" | "error";
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role="status"
      className={cn(
        "flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-[13px] font-medium animate-fade-rise",
        kind === "success"
          ? "border-success/20 bg-success-subtle text-success-text"
          : "border-danger/20 bg-danger-subtle text-danger-text",
        className,
      )}
    >
      {kind === "success" ? (
        <CheckCircleIcon size={16} className="mt-0.5 shrink-0" />
      ) : (
        <AlertIcon size={16} className="mt-0.5 shrink-0" />
      )}
      <span>{children}</span>
    </div>
  );
}
