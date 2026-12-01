"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import AppShell, { notifyWorkQueueChanged } from "@/components/AppShell";
import ChannelBadge from "@/components/ChannelBadge";
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import { PageLoader } from "@/components/ui/Spinner";
import { cn } from "@/lib/cn";
import {
  AlertIcon,
  BagIcon,
  ChatIcon,
  CheckIcon,
  CopyIcon,
  PhoneIcon,
  SearchIcon,
  TargetIcon,
} from "@/components/ui/icons";
import {
  getMe,
  getOrders,
  getLeads,
  getWorkQueueSummary,
  updateOrder,
  updateLead,
  markAllSeen,
  ApiError,
  Me,
  Order,
  OrderStatus,
  Lead,
  LeadStatus,
  WorkQueueSummary,
} from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";
import { formatRelativeTime } from "@/lib/time";

const POLL_MS = 10_000;

type Tab = "orders" | "leads";

const ORDER_STATUS: Record<OrderStatus, { label: string; tone: "accent" | "warning" | "success" | "danger" | "neutral" }> = {
  confirmed: { label: "To dispatch", tone: "warning" },
  dispatched: { label: "Out for delivery", tone: "accent" },
  delivered: { label: "Delivered", tone: "success" },
  refused: { label: "Refused", tone: "danger" },
  returned: { label: "Returned", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

// The one obvious next step for each active order, so the common path is
// a single click.
const NEXT_ORDER_STEP: Partial<Record<OrderStatus, { to: OrderStatus; label: string }>> = {
  confirmed: { to: "dispatched", label: "Mark dispatched" },
  dispatched: { to: "delivered", label: "Mark delivered" },
};

const ORDER_FILTERS: { key: string; label: string; match: (o: Order) => boolean }[] = [
  { key: "active", label: "Active", match: (o) => o.status === "confirmed" || o.status === "dispatched" },
  { key: "confirmed", label: "To dispatch", match: (o) => o.status === "confirmed" },
  { key: "dispatched", label: "Out for delivery", match: (o) => o.status === "dispatched" },
  { key: "delivered", label: "Delivered", match: (o) => o.status === "delivered" },
  { key: "problems", label: "Refused / returned", match: (o) => o.status === "refused" || o.status === "returned" },
  { key: "cancelled", label: "Cancelled", match: (o) => o.status === "cancelled" },
  { key: "all", label: "All", match: () => true },
];

const LEAD_STATUS: Record<LeadStatus, { label: string; tone: "accent" | "warning" | "success" | "neutral" }> = {
  new: { label: "New", tone: "warning" },
  contacted: { label: "Contacted", tone: "accent" },
  converted: { label: "Won", tone: "success" },
  lost: { label: "Lost", tone: "neutral" },
};

const LEAD_FILTERS: { key: string; label: string; match: (l: Lead) => boolean }[] = [
  { key: "open", label: "Open", match: (l) => l.status === "new" || l.status === "contacted" },
  { key: "new", label: "New", match: (l) => l.status === "new" },
  { key: "contacted", label: "Contacted", match: (l) => l.status === "contacted" },
  { key: "converted", label: "Won", match: (l) => l.status === "converted" },
  { key: "lost", label: "Lost", match: (l) => l.status === "lost" },
  { key: "all", label: "All", match: () => true },
];

function money(n: number | null | undefined) {
  if (n === null || n === undefined) return null;
  return `Rs ${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

function orderCourierText(o: Order) {
  const lines = [`Order #${o.id}`, `Name: ${o.customer_name || "-"}`];
  if (o.delivery_phone) lines.push(`Phone: ${o.delivery_phone}`);
  if (o.delivery_address) lines.push(`Address: ${o.delivery_address}`);
  if (o.items.length) {
    lines.push(
      "Items: " +
        o.items.map((i) => `${i.quantity} x ${i.name}${i.variant ? ` (${i.variant})` : ""}`).join(", "),
    );
  } else {
    lines.push(`Items: ${o.summary}`);
  }
  if (o.total !== null) lines.push(`Collect: ${o.payment_method === "prepaid" ? "Prepaid — Rs 0" : money(o.total)}`);
  return lines.join("\n");
}

export default function OrdersAndLeadsPage() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [leads, setLeads] = useState<Lead[]>([]);
  const [summary, setSummary] = useState<WorkQueueSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<Tab>("orders");
  const [orderFilter, setOrderFilter] = useState("active");
  const [leadFilter, setLeadFilter] = useState("open");
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);

  // ?tab=leads deep-links (e.g. from a notification).
  useEffect(() => {
    const t = new URLSearchParams(window.location.search).get("tab");
    if (t === "leads" || t === "orders") setTab(t);
  }, []);

  const load = useCallback(async () => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    try {
      const [o, l, s] = await Promise.all([getOrders(token), getLeads(token), getWorkQueueSummary(token)]);
      setOrders(o);
      setLeads(l);
      setSummary(s);
    } catch {
      // transient poll failure — the next poll retries (an expired login
      // is caught by the getMe check below)
    }
  }, [router]);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    getMe(token)
      .then(setMe)
      .catch(() => {
        clearToken();
        router.replace("/login");
      });
  }, [router]);

  useEffect(() => {
    load().finally(() => setLoading(false));
    const interval = setInterval(load, POLL_MS);
    return () => clearInterval(interval);
  }, [load]);

  const visibleOrders = useMemo(() => {
    const f = ORDER_FILTERS.find((x) => x.key === orderFilter) ?? ORDER_FILTERS[0];
    const q = query.trim().toLowerCase();
    return orders.filter(
      (o) =>
        f.match(o) &&
        (!q ||
          `#${o.id} ${o.customer_name ?? ""} ${o.customer_phone} ${o.delivery_phone ?? ""} ${o.delivery_address ?? ""} ${o.summary}`
            .toLowerCase()
            .includes(q)),
    );
  }, [orders, orderFilter, query]);

  const visibleLeads = useMemo(() => {
    const f = LEAD_FILTERS.find((x) => x.key === leadFilter) ?? LEAD_FILTERS[0];
    const q = query.trim().toLowerCase();
    return leads.filter(
      (l) =>
        f.match(l) &&
        (!q ||
          `${l.customer_name ?? ""} ${l.customer_phone} ${l.contact_phone ?? ""} ${l.interest} ${l.notes ?? ""}`
            .toLowerCase()
            .includes(q)),
    );
  }, [leads, leadFilter, query]);

  async function changeOrder(o: Order, data: Parameters<typeof updateOrder>[2]) {
    const token = getToken();
    if (!token) return;
    setError(null);
    try {
      const updated = await updateOrder(token, o.id, data);
      setOrders((prev) => prev.map((x) => (x.id === o.id ? updated : x)));
      notifyWorkQueueChanged();
      getWorkQueueSummary(token).then(setSummary).catch(() => {});
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't update the order.");
    }
  }

  async function changeLead(l: Lead, data: Parameters<typeof updateLead>[2]) {
    const token = getToken();
    if (!token) return;
    setError(null);
    try {
      const updated = await updateLead(token, l.id, data);
      setLeads((prev) => prev.map((x) => (x.id === l.id ? updated : x)));
      notifyWorkQueueChanged();
      getWorkQueueSummary(token).then(setSummary).catch(() => {});
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't update the lead.");
    }
  }

  async function handleMarkAllSeen() {
    const token = getToken();
    if (!token) return;
    await markAllSeen(token, tab);
    notifyWorkQueueChanged();
    await load();
  }

  if (loading) return <PageLoader />;

  const unseenInTab = tab === "orders" ? summary?.new_orders ?? 0 : summary?.new_leads ?? 0;

  return (
    <AppShell
      me={me}
      title="Orders & Leads"
      actions={
        unseenInTab > 0 ? (
          <Button size="sm" variant="secondary" icon={<CheckIcon size={15} />} onClick={handleMarkAllSeen}>
            Mark all as read
          </Button>
        ) : undefined
      }
    >
      {summary && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat
            label="To dispatch"
            value={summary.to_dispatch}
            onClick={() => {
              setTab("orders");
              setOrderFilter("confirmed");
            }}
          />
          <Stat
            label="Out for delivery"
            value={summary.out_for_delivery}
            onClick={() => {
              setTab("orders");
              setOrderFilter("dispatched");
            }}
          />
          <Stat
            label="Open leads"
            value={summary.open_leads}
            onClick={() => {
              setTab("leads");
              setLeadFilter("open");
            }}
          />
          <Stat
            label="Delivered this month"
            value={summary.delivered_this_month}
            sub={money(summary.delivered_value_this_month) ?? undefined}
            onClick={() => {
              setTab("orders");
              setOrderFilter("delivered");
            }}
          />
        </div>
      )}

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl border border-border bg-surface-2 p-1" role="tablist">
          <TabButton active={tab === "orders"} onClick={() => setTab("orders")} count={summary?.new_orders}>
            <BagIcon size={15} /> Orders
          </TabButton>
          <TabButton active={tab === "leads"} onClick={() => setTab("leads")} count={summary?.new_leads}>
            <TargetIcon size={15} /> Leads
          </TabButton>
        </div>
        <div className="relative w-full sm:w-64">
          <SearchIcon
            size={15}
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-subtle"
          />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={tab === "orders" ? "Search name, phone, address, #id" : "Search name, phone, interest"}
            className="h-9 w-full rounded-lg border border-border-strong bg-surface pl-9 pr-3 text-[13px] text-fg placeholder:text-fg-subtle outline-none transition-[border,box-shadow] focus:border-accent focus:ring-4 focus:ring-accent/15"
          />
        </div>
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {(tab === "orders" ? ORDER_FILTERS : LEAD_FILTERS).map((f) => {
          const active = (tab === "orders" ? orderFilter : leadFilter) === f.key;
          const count =
            tab === "orders"
              ? orders.filter((o) => ORDER_FILTERS.find((x) => x.key === f.key)!.match(o)).length
              : leads.filter((l) => LEAD_FILTERS.find((x) => x.key === f.key)!.match(l)).length;
          return (
            <button
              key={f.key}
              onClick={() => (tab === "orders" ? setOrderFilter(f.key) : setLeadFilter(f.key))}
              className={cn(
                "rounded-full border px-3 py-1 text-[12px] font-semibold transition-colors",
                active
                  ? "border-accent-border bg-accent-subtle text-accent"
                  : "border-border bg-surface text-fg-muted hover:bg-surface-2 hover:text-fg",
              )}
            >
              {f.label} <span className="ml-0.5 font-medium opacity-70">{count}</span>
            </button>
          );
        })}
      </div>

      {error && <p className="mt-3 text-[13px] font-medium text-danger-text">{error}</p>}

      <div className="mt-4 space-y-3">
        {tab === "orders" ? (
          visibleOrders.length === 0 ? (
            <Empty
              icon={<BagIcon size={20} />}
              title={query ? "No matching orders" : "Nothing here"}
              body="When the bot confirms an order in any chat, it lands here — ready to dispatch."
            />
          ) : (
            visibleOrders.map((o) => <OrderCard key={o.id} order={o} onChange={(d) => changeOrder(o, d)} />)
          )
        ) : visibleLeads.length === 0 ? (
          <Empty
            icon={<TargetIcon size={20} />}
            title={query ? "No matching leads" : "No leads here"}
            body="When a customer shows interest but doesn't order yet — a bulk quote, a callback, a restock request — the bot saves them here so you can follow up."
          />
        ) : (
          visibleLeads.map((l) => <LeadCard key={l.id} lead={l} onChange={(d) => changeLead(l, d)} />)
        )}
      </div>
    </AppShell>
  );
}

function OrderCard({
  order: o,
  onChange,
}: {
  order: Order;
  onChange: (data: Parameters<typeof updateOrder>[2]) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const status = ORDER_STATUS[o.status] ?? { label: o.status, tone: "neutral" as const };
  const next = NEXT_ORDER_STEP[o.status];
  const name = o.customer_name || o.customer_phone;

  async function run(data: Parameters<typeof updateOrder>[2]) {
    setBusy(true);
    try {
      await onChange(data);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(orderCourierText(o));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked — nothing to do */
    }
    if (!o.seen) onChange({ seen: true });
  }

  return (
    <article
      onClick={() => !o.seen && onChange({ seen: true })}
      className={cn(
        "rounded-2xl border bg-surface p-4 shadow-xs transition-colors",
        o.seen ? "border-border" : "border-accent-border ring-1 ring-accent/20",
      )}
    >
      <header className="flex flex-wrap items-center gap-2">
        {!o.seen && <span className="h-2 w-2 rounded-full bg-accent" aria-label="New" />}
        <span className="text-[14px] font-bold text-fg">{name}</span>
        <ChannelBadge type={o.channel_type} showLabel={false} />
        <span className="text-[12px] text-fg-subtle">#{o.id} · {formatRelativeTime(o.created_at)}</span>
        <Badge tone={status.tone} dot className="ml-auto">
          {status.label}
        </Badge>
      </header>

      {o.customer_refusal_count > 0 && (
        <p className="mt-3 flex items-start gap-2 rounded-lg bg-danger-subtle px-3 py-2 text-[12px] font-medium text-danger-text">
          <AlertIcon size={14} className="mt-px shrink-0" />
          This customer refused or returned {o.customer_refusal_count} earlier order
          {o.customer_refusal_count === 1 ? "" : "s"}. Consider calling to confirm before dispatch.
        </p>
      )}

      <div className="mt-3 grid gap-4 sm:grid-cols-[1fr_auto]">
        <div className="min-w-0">
          {o.items.length > 0 ? (
            <ul className="space-y-1 text-[13px] text-fg">
              {o.items.map((i, idx) => (
                <li key={idx} className="flex justify-between gap-3">
                  <span className="min-w-0">
                    <span className="font-semibold">{i.quantity} ×</span> {i.name}
                    {i.variant ? <span className="text-fg-muted"> ({i.variant})</span> : null}
                  </span>
                  {i.unit_price ? (
                    <span className="shrink-0 text-fg-muted">{money(i.unit_price * i.quantity)}</span>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-fg">{o.summary}</p>
          )}
          {(o.delivery_address || o.delivery_phone) && (
            <dl className="mt-3 space-y-1 text-[12px]">
              {o.delivery_address && (
                <div className="flex gap-2">
                  <dt className="w-16 shrink-0 text-fg-subtle">Address</dt>
                  <dd className="text-fg">{o.delivery_address}</dd>
                </div>
              )}
              {o.delivery_phone && (
                <div className="flex gap-2">
                  <dt className="w-16 shrink-0 text-fg-subtle">Phone</dt>
                  <dd>
                    <a href={`tel:${o.delivery_phone}`} className="font-medium text-accent hover:underline">
                      {o.delivery_phone}
                    </a>
                  </dd>
                </div>
              )}
            </dl>
          )}
        </div>
        {o.total !== null && (
          <div className="text-left sm:text-right">
            <p className="text-[18px] font-bold text-fg">{money(o.total)}</p>
            <p className="text-[11px] font-semibold uppercase tracking-wide text-fg-subtle">
              {o.payment_method === "prepaid" ? "Prepaid" : "Cash on delivery"}
              {o.delivery_charge ? ` · incl. ${money(o.delivery_charge)} delivery` : ""}
            </p>
          </div>
        )}
      </div>

      <footer className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3" onClick={(e) => e.stopPropagation()}>
        {next && (
          <Button size="sm" loading={busy} onClick={() => run({ status: next.to })}>
            {next.label}
          </Button>
        )}
        <Link
          href={`/inbox?c=${o.conversation_id}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-surface px-3 text-[13px] font-semibold text-fg shadow-xs hover:bg-surface-2"
        >
          <ChatIcon size={14} /> Open chat
        </Link>
        <Button size="sm" variant="ghost" icon={copied ? <CheckIcon size={14} /> : <CopyIcon size={14} />} onClick={copy}>
          {copied ? "Copied" : "Copy for courier"}
        </Button>
        {o.delivery_phone && (
          <a
            href={`tel:${o.delivery_phone}`}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[13px] font-semibold text-fg-muted hover:bg-surface-2 hover:text-fg sm:hidden"
          >
            <PhoneIcon size={14} /> Call
          </a>
        )}
        <label className="ml-auto flex items-center gap-1.5 text-[12px] text-fg-subtle">
          Status
          <select
            value={o.status}
            disabled={busy}
            onChange={(e) => run({ status: e.target.value as OrderStatus })}
            className="h-8 rounded-lg border border-border-strong bg-surface px-2 text-[12px] font-semibold text-fg outline-none focus:border-accent"
          >
            {(Object.keys(ORDER_STATUS) as OrderStatus[]).map((s) => (
              <option key={s} value={s}>
                {ORDER_STATUS[s].label}
              </option>
            ))}
          </select>
        </label>
      </footer>
    </article>
  );
}

function LeadCard({
  lead: l,
  onChange,
}: {
  lead: Lead;
  onChange: (data: Parameters<typeof updateLead>[2]) => Promise<void>;
}) {
  const [notes, setNotes] = useState(l.notes ?? "");
  const [busy, setBusy] = useState(false);
  const status = LEAD_STATUS[l.status] ?? { label: l.status, tone: "neutral" as const };
  const name = l.customer_name || l.customer_phone;
  const open = l.status === "new" || l.status === "contacted";

  // Keep the box in sync when a poll brings newer notes and the user isn't mid-edit.
  useEffect(() => {
    setNotes(l.notes ?? "");
  }, [l.notes]);

  async function run(data: Parameters<typeof updateLead>[2]) {
    setBusy(true);
    try {
      await onChange(data);
    } finally {
      setBusy(false);
    }
  }

  return (
    <article
      onClick={() => !l.seen && onChange({ seen: true })}
      className={cn(
        "rounded-2xl border bg-surface p-4 shadow-xs",
        l.seen ? "border-border" : "border-accent-border ring-1 ring-accent/20",
      )}
    >
      <header className="flex flex-wrap items-center gap-2">
        {!l.seen && <span className="h-2 w-2 rounded-full bg-accent" aria-label="New" />}
        <span className="text-[14px] font-bold text-fg">{name}</span>
        <ChannelBadge type={l.channel_type} showLabel={false} />
        <span className="text-[12px] text-fg-subtle">{formatRelativeTime(l.updated_at || l.created_at)}</span>
        <Badge tone={status.tone} dot className="ml-auto">
          {status.label}
        </Badge>
      </header>

      <p className="mt-3 text-[13px] leading-relaxed text-fg">{l.interest}</p>
      {l.contact_phone && (
        <p className="mt-2 text-[12px]">
          <span className="text-fg-subtle">Phone </span>
          <a href={`tel:${l.contact_phone}`} className="font-medium text-accent hover:underline">
            {l.contact_phone}
          </a>
        </p>
      )}

      <textarea
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        onClick={(e) => e.stopPropagation()}
        onBlur={() => {
          if (notes !== (l.notes ?? "")) run({ notes });
        }}
        placeholder="Your follow-up notes (saved automatically)"
        rows={2}
        className="mt-3 w-full resize-y rounded-lg border border-border bg-surface-2 px-3 py-2 text-[12px] text-fg placeholder:text-fg-subtle outline-none focus:border-accent focus:ring-4 focus:ring-accent/15"
      />

      <footer className="mt-3 flex flex-wrap items-center gap-2" onClick={(e) => e.stopPropagation()}>
        {l.status === "new" && (
          <Button size="sm" loading={busy} onClick={() => run({ status: "contacted" })}>
            Mark contacted
          </Button>
        )}
        <Link
          href={`/inbox?c=${l.conversation_id}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-surface px-3 text-[13px] font-semibold text-fg shadow-xs hover:bg-surface-2"
        >
          <ChatIcon size={14} /> Open chat
        </Link>
        {open ? (
          <>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => run({ status: "converted" })}>
              Won
            </Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => run({ status: "lost" })}>
              Lost
            </Button>
          </>
        ) : (
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => run({ status: "contacted" })}>
            Reopen
          </Button>
        )}
      </footer>
    </article>
  );
}

function Stat({ label, value, sub, onClick }: { label: string; value: number; sub?: string; onClick?: () => void }) {
  return (
    <button
      onClick={onClick}
      className="rounded-2xl border border-border bg-surface px-4 py-3 text-left shadow-xs transition-colors hover:bg-surface-2"
    >
      <p className="text-[11px] font-semibold uppercase tracking-wide text-fg-subtle">{label}</p>
      <p className="mt-1 text-[22px] font-bold leading-none text-fg">{value}</p>
      {sub && <p className="mt-1 text-[12px] text-fg-muted">{sub}</p>}
    </button>
  );
}

function TabButton({
  active,
  count,
  onClick,
  children,
}: {
  active: boolean;
  count?: number;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-[13px] font-semibold transition-colors",
        active ? "bg-surface text-fg shadow-xs" : "text-fg-muted hover:text-fg",
      )}
    >
      {children}
      {count ? (
        <span className="min-w-5 rounded-full bg-danger px-1.5 py-px text-center text-[11px] font-bold text-danger-fg">
          {count}
        </span>
      ) : null}
    </button>
  );
}

function Empty({ icon, title, body }: { icon: React.ReactNode; title: string; body: string }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-2xl border border-dashed border-border px-6 py-14 text-center">
      <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-surface-2 text-fg-subtle">{icon}</span>
      <p className="text-sm font-semibold text-fg">{title}</p>
      <p className="max-w-sm text-[13px] text-fg-muted">{body}</p>
    </div>
  );
}
