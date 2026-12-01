"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import Avatar from "@/components/Avatar";
import { cn } from "@/lib/cn";
import { clearToken, getToken } from "@/lib/auth";
import { getWorkQueueSummary, type Me, type WorkQueueSummary } from "@/lib/api";
import {
  BagIcon,
  InboxIcon,
  SettingsIcon,
  LogoutIcon,
  PanelLeftIcon,
  MenuIcon,
  XIcon,
} from "@/components/ui/icons";

type NavItem = {
  href: string;
  label: string;
  Icon: typeof InboxIcon;
  // Count shown on the item so new work is visible from any page.
  count?: (s: WorkQueueSummary) => number;
  countTitle?: string;
};

const NAV: NavItem[] = [
  { href: "/inbox", label: "Inbox", Icon: InboxIcon, count: (s) => s.needs_human, countTitle: "chats waiting for a person" },
  {
    href: "/orders",
    label: "Orders & Leads",
    Icon: BagIcon,
    count: (s) => s.new_orders + s.new_leads,
    countTitle: "new orders and leads",
  },
  { href: "/dashboard", label: "Settings", Icon: SettingsIcon },
];

const SUMMARY_POLL_MS = 15_000;
// Pages fire this after changing an order/lead/chat so badges update now
// rather than on the next poll.
export const WORK_QUEUE_CHANGED = "workqueue:changed";

export function notifyWorkQueueChanged() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(WORK_QUEUE_CHANGED));
}

function useWorkQueueSummary(): WorkQueueSummary | null {
  const [summary, setSummary] = useState<WorkQueueSummary | null>(null);
  useEffect(() => {
    let cancelled = false;
    async function load() {
      const token = getToken();
      if (!token) return;
      try {
        const data = await getWorkQueueSummary(token);
        if (!cancelled) setSummary(data);
      } catch {
        // transient failure — next poll retries
      }
    }
    load();
    const interval = setInterval(load, SUMMARY_POLL_MS);
    window.addEventListener(WORK_QUEUE_CHANGED, load);
    window.addEventListener("focus", load);
    return () => {
      cancelled = true;
      clearInterval(interval);
      window.removeEventListener(WORK_QUEUE_CHANGED, load);
      window.removeEventListener("focus", load);
    };
  }, []);
  return summary;
}

const COLLAPSE_KEY = "sidebar_collapsed";

export default function AppShell({
  me,
  title,
  actions,
  bleed = false,
  children,
}: {
  me: Me | null;
  title: string;
  actions?: ReactNode;
  bleed?: boolean;
  children: ReactNode;
}) {
  const router = useRouter();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const summary = useWorkQueueSummary();
  const pending = summary ? summary.new_orders + summary.new_leads + summary.needs_human : 0;

  // "(3) Orders & Leads" in the browser tab, so a pinned tab shows new work.
  useEffect(() => {
    document.title = `${pending > 0 ? `(${pending}) ` : ""}${title} · Order Bot`;
  }, [pending, title]);

  useEffect(() => {
    try {
      setCollapsed(localStorage.getItem(COLLAPSE_KEY) === "1");
    } catch {
      /* storage unavailable — keep default */
    }
  }, []);

  function toggleCollapsed() {
    setCollapsed((v) => {
      const next = !v;
      try {
        localStorage.setItem(COLLAPSE_KEY, next ? "1" : "0");
      } catch {
        /* ignore */
      }
      return next;
    });
  }

  function handleLogout() {
    clearToken();
    router.replace("/login");
  }

  return (
    <div className="flex h-screen overflow-hidden bg-canvas">
      {/* Desktop sidebar */}
      <aside
        className={cn(
          "hidden shrink-0 border-r border-border bg-surface-2 transition-[width] duration-200 lg:flex lg:flex-col",
          collapsed ? "w-16" : "w-60",
        )}
      >
        <SidebarContent
          me={me}
          summary={summary}
          collapsed={collapsed}
          onToggle={toggleCollapsed}
          onLogout={handleLogout}
        />
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <div
            className="absolute inset-0 bg-black/40 backdrop-blur-[2px]"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="absolute left-0 top-0 flex h-full w-64 flex-col border-r border-border bg-surface-2 shadow-lg animate-fade-rise">
            <SidebarContent
              me={me}
              summary={summary}
              collapsed={false}
              mobile
              onClose={() => setMobileOpen(false)}
              onLogout={handleLogout}
            />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border bg-surface/80 px-4 backdrop-blur-md sm:px-6">
          <button
            onClick={() => setMobileOpen(true)}
            className="relative -ml-1 rounded-lg p-2 text-fg-muted transition-colors hover:bg-surface-2 hover:text-fg lg:hidden"
            aria-label="Open navigation"
          >
            <MenuIcon size={18} />
            {pending > 0 && (
              <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-danger" aria-hidden="true" />
            )}
          </button>
          <h1 className="truncate text-[15px] font-bold text-fg">{title}</h1>
          {actions && <div className="ml-auto flex items-center gap-2">{actions}</div>}
        </header>

        <main
          className={cn(
            "flex-1",
            bleed ? "overflow-hidden" : "overflow-y-auto",
          )}
        >
          {bleed ? (
            children
          ) : (
            <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6 lg:py-8">{children}</div>
          )}
        </main>
      </div>
    </div>
  );
}

function SidebarContent({
  me,
  summary,
  collapsed,
  mobile = false,
  onToggle,
  onClose,
  onLogout,
}: {
  me: Me | null;
  summary: WorkQueueSummary | null;
  collapsed: boolean;
  mobile?: boolean;
  onToggle?: () => void;
  onClose?: () => void;
  onLogout: () => void;
}) {
  const pathname = usePathname();
  const initial = me?.client_name?.[0]?.toUpperCase() || "B";

  return (
    <>
      <div
        className={cn(
          "flex h-14 items-center border-b border-border",
          collapsed ? "justify-center px-0" : "px-3",
        )}
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent text-sm font-extrabold text-accent-fg shadow-xs">
            {initial}
          </span>
          {!collapsed && (
            <span className="truncate text-sm font-bold text-fg">
              {me?.client_name || "Order Bot"}
            </span>
          )}
        </div>
        {!collapsed && mobile && (
          <button
            onClick={onClose}
            className="ml-auto rounded-lg p-1.5 text-fg-muted hover:bg-surface hover:text-fg"
            aria-label="Close navigation"
          >
            <XIcon size={18} />
          </button>
        )}
        {!collapsed && !mobile && onToggle && (
          <button
            onClick={onToggle}
            className="ml-auto rounded-lg p-1.5 text-fg-muted hover:bg-surface hover:text-fg"
            aria-label="Collapse sidebar"
          >
            <PanelLeftIcon size={16} />
          </button>
        )}
      </div>

      <nav className="flex-1 space-y-1 p-2">
        {NAV.map(({ href, label, Icon, count, countTitle }) => {
          const active = pathname === href;
          const n = summary && count ? count(summary) : 0;
          return (
            <Link
              key={href}
              href={href}
              onClick={onClose}
              title={collapsed ? (n > 0 ? `${label} — ${n} ${countTitle}` : label) : undefined}
              className={cn(
                "group relative flex items-center gap-3 rounded-lg px-3 py-2 text-[13px] font-semibold transition-colors",
                collapsed && "justify-center px-0",
                active
                  ? "bg-accent-subtle text-accent"
                  : "text-fg-muted hover:bg-surface hover:text-fg",
              )}
            >
              <Icon size={18} className={active ? "text-accent" : "text-fg-subtle group-hover:text-fg"} />
              {!collapsed && label}
              {n > 0 &&
                (collapsed ? (
                  <span className="absolute right-2.5 top-1.5 h-2 w-2 rounded-full bg-danger" aria-hidden="true" />
                ) : (
                  <span
                    className="ml-auto min-w-5 rounded-full bg-danger px-1.5 py-px text-center text-[11px] font-bold text-danger-fg"
                    title={`${n} ${countTitle}`}
                  >
                    {n > 99 ? "99+" : n}
                  </span>
                ))}
            </Link>
          );
        })}
      </nav>

      {!mobile && collapsed && onToggle && (
        <button
          onClick={onToggle}
          className="mx-2 mb-2 flex items-center justify-center rounded-lg py-2 text-fg-subtle hover:bg-surface hover:text-fg"
          aria-label="Expand sidebar"
        >
          <PanelLeftIcon size={16} />
        </button>
      )}

      <div className="border-t border-border p-2">
        {collapsed ? (
          <div className="flex flex-col items-center gap-1">
            <Avatar name={me?.name || "?"} size="sm" />
            <button
              onClick={onLogout}
              className="rounded-lg p-2 text-fg-subtle hover:bg-surface hover:text-danger-text"
              aria-label="Log out"
            >
              <LogoutIcon size={16} />
            </button>
          </div>
        ) : (
          <div className="flex items-center gap-2.5 rounded-lg px-2 py-1.5">
            <Avatar name={me?.name || "?"} size="sm" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13px] font-semibold text-fg">{me?.name}</p>
              <p className="truncate text-[11px] text-fg-subtle">{me?.email}</p>
            </div>
            <button
              onClick={onLogout}
              className="rounded-lg p-1.5 text-fg-subtle transition-colors hover:bg-surface hover:text-danger-text"
              aria-label="Log out"
              title="Log out"
            >
              <LogoutIcon size={16} />
            </button>
          </div>
        )}
      </div>
    </>
  );
}
