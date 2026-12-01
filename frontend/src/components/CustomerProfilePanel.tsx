"use client";

import { useEffect, useState } from "react";
import Avatar from "@/components/Avatar";
import ChannelBadge from "@/components/ChannelBadge";
import Badge from "@/components/ui/Badge";
import Spinner from "@/components/ui/Spinner";
import { XIcon, BagIcon } from "@/components/ui/icons";
import { getConversationOrders, ApiError, Conversation, Order } from "@/lib/api";
import { getToken } from "@/lib/auth";
import { formatDate } from "@/lib/time";

const ORDER_LABEL: Record<string, string> = {
  confirmed: "To dispatch",
  dispatched: "Out for delivery",
  delivered: "Delivered",
  refused: "Refused",
  returned: "Returned",
  cancelled: "Cancelled",
};

const ORDER_TONE: Record<string, "warning" | "accent" | "success" | "danger" | "neutral"> = {
  confirmed: "warning",
  dispatched: "accent",
  delivered: "success",
  refused: "danger",
  returned: "danger",
  cancelled: "neutral",
};

const ID_LABEL: Record<string, string> = {
  whatsapp: "Phone number",
  messenger: "Messenger ID",
  instagram: "Instagram ID",
};

export default function CustomerProfilePanel({
  conversation,
  onClose,
}: {
  conversation: Conversation;
  onClose: () => void;
}) {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const displayName = conversation.customer_name || "Unknown customer";

  useEffect(() => {
    let cancelled = false;
    const token = getToken();
    if (!token) return;
    setOrders(null);
    setError(null);
    getConversationOrders(token, conversation.id)
      .then((data) => {
        if (!cancelled) setOrders(data);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : "Couldn't load order history.");
      });
    return () => {
      cancelled = true;
    };
  }, [conversation.id]);

  return (
    <aside className="flex w-72 shrink-0 flex-col overflow-y-auto border-l border-border bg-surface animate-fade-rise">
      <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
        <h2 className="text-[13px] font-bold text-fg">Customer</h2>
        <button
          onClick={onClose}
          aria-label="Close customer panel"
          className="rounded-lg p-1.5 text-fg-subtle transition-colors hover:bg-surface-2 hover:text-fg"
        >
          <XIcon size={16} />
        </button>
      </div>

      <div className="flex flex-col items-center gap-3 px-4 py-6 text-center">
        <Avatar name={displayName} size="lg" />
        <div>
          <p className="font-bold text-fg">{displayName}</p>
          <div className="mt-1.5 flex justify-center">
            <ChannelBadge type={conversation.channel_type} />
          </div>
        </div>
      </div>

      <dl className="space-y-2.5 border-t border-border px-4 py-4 text-[13px]">
        <Row label={ID_LABEL[conversation.channel_type] || "ID"}>
          <span className="font-mono text-[12px]">{conversation.customer_phone}</span>
        </Row>
        <Row label="Customer since">{formatDate(conversation.created_at)}</Row>
        <Row label="Handled by">
          {conversation.assignee_type === "human" ? (
            <Badge tone="warning">You</Badge>
          ) : (
            <Badge tone="accent">AI</Badge>
          )}
        </Row>
      </dl>

      <div className="flex-1 border-t border-border px-4 py-4">
        <h3 className="text-[13px] font-bold text-fg">Orders</h3>
        {error && <p className="mt-2 text-[13px] text-danger-text">{error}</p>}
        {!error && orders === null && (
          <p className="mt-3 flex items-center gap-2 text-[13px] text-fg-muted">
            <Spinner size={14} /> Loading…
          </p>
        )}
        {orders !== null && orders.length === 0 && (
          <div className="mt-4 flex flex-col items-center gap-1.5 text-center">
            <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-surface-2 text-fg-subtle">
              <BagIcon size={16} />
            </span>
            <p className="text-[12px] text-fg-muted">No orders in this conversation yet.</p>
          </div>
        )}
        <ul className="mt-3 space-y-2">
          {orders?.map((order) => (
            <li key={order.id} className="rounded-xl border border-border bg-surface-2 p-3">
              <div className="flex items-center justify-between gap-2">
                <Badge tone={ORDER_TONE[order.status] ?? "neutral"} dot>
                  {ORDER_LABEL[order.status] ?? order.status}
                </Badge>
                <span className="text-[11px] text-fg-subtle">{formatDate(order.created_at)}</span>
              </div>
              <p className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-fg-muted">
                {order.summary}
              </p>
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <dt className="text-fg-subtle">{label}</dt>
      <dd className="text-right text-fg">{children}</dd>
    </div>
  );
}
