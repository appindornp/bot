"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import AppShell, { notifyWorkQueueChanged } from "@/components/AppShell";
import ChannelBadge from "@/components/ChannelBadge";
import Avatar from "@/components/Avatar";
import CustomerProfilePanel from "@/components/CustomerProfilePanel";
import Button from "@/components/ui/Button";
import Badge from "@/components/ui/Badge";
import { PageLoader } from "@/components/ui/Spinner";
import { cn } from "@/lib/cn";
import { AlertIcon, InboxIcon, SearchIcon, SendIcon, SparklesIcon, UserIcon } from "@/components/ui/icons";
import {
  getMe,
  getConversations,
  getMessages,
  sendReply,
  takeoverConversation,
  handbackConversation,
  ApiError,
  Me,
  Conversation,
  Message,
} from "@/lib/api";
import { clearToken, getToken } from "@/lib/auth";
import { formatRelativeTime, formatTime, formatTimeLeft, parseUtc } from "@/lib/time";

const CONV_POLL_MS = 5000;
const MSG_POLL_MS = 3000;

// Meta channels only accept free (non-template) replies within 24h of the
// customer's last message. Other channels (e.g. the WAWP "whatsapp" one)
// have no such window.
const WINDOWED_CHANNELS = new Set(["whatsapp_cloud", "messenger", "instagram"]);
const WINDOW_WARN_MINUTES = 120;

type View = "all" | "human" | "orders" | "leads";

const VIEWS: { key: View; label: string; match: (c: Conversation) => boolean }[] = [
  { key: "all", label: "All", match: () => true },
  { key: "human", label: "Needs you", match: (c) => c.assignee_type === "human" },
  { key: "orders", label: "Orders", match: (c) => c.open_order_count > 0 },
  { key: "leads", label: "Leads", match: (c) => c.has_open_lead },
];

type ReplyWindow =
  | { applies: false }
  | { applies: true; open: false }
  | { applies: true; open: true; timeLeft: string; endingSoon: boolean };

function getReplyWindow(c: Conversation, now: number): ReplyWindow {
  if (!WINDOWED_CHANNELS.has(c.channel_type)) return { applies: false };
  const expiresAt = c.reply_window_expires_at;
  // Re-check the expiry locally so the UI locks the moment the window
  // closes, not up to one poll later.
  const timeLeft = expiresAt ? formatTimeLeft(expiresAt, now) : null;
  if (!c.reply_window_open || !expiresAt || !timeLeft) return { applies: true, open: false };
  const minutesLeft = (parseUtc(expiresAt).getTime() - now) / 60000;
  return { applies: true, open: true, timeLeft, endingSoon: minutesLeft <= WINDOW_WARN_MINUTES };
}

export default function InboxPage() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [view, setView] = useState<View>("all");
  const [replyText, setReplyText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const messagesEndRef = useRef<HTMLDivElement>(null);

  // Keeps the reply-window countdown ticking between polls.
  useEffect(() => {
    const interval = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(interval);
  }, []);

  const loadConversations = useCallback(async () => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    try {
      const data = await getConversations(token);
      setConversations(data);
    } catch (err) {
      if (err instanceof ApiError) {
        clearToken();
        router.replace("/login");
      }
    }
  }, [router]);

  const loadMessages = useCallback(async (conversationId: number) => {
    const token = getToken();
    if (!token) return;
    try {
      const data = await getMessages(token, conversationId);
      setMessages(data);
    } catch {
      // transient poll failure — the next poll will retry
    }
  }, []);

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
    loadConversations().finally(() => setLoading(false));
    const interval = setInterval(loadConversations, CONV_POLL_MS);
    return () => clearInterval(interval);
  }, [loadConversations]);

  // /inbox?c=123 (from the Orders & Leads page) opens that chat directly.
  useEffect(() => {
    const c = Number(new URLSearchParams(window.location.search).get("c"));
    if (c) setSelectedId(c);
  }, []);

  // On wide screens, open the newest conversation so the thread pane is never
  // empty on arrival. Small screens keep the list-first flow.
  useEffect(() => {
    if (
      selectedId === null &&
      conversations.length > 0 &&
      typeof window !== "undefined" &&
      window.matchMedia("(min-width: 640px)").matches
    ) {
      setSelectedId(conversations[0].id);
    }
  }, [conversations, selectedId]);

  useEffect(() => {
    if (selectedId === null) return;
    loadMessages(selectedId);
    const interval = setInterval(() => loadMessages(selectedId), MSG_POLL_MS);
    return () => clearInterval(interval);
  }, [selectedId, loadMessages]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const selectedConversation = conversations.find((c) => c.id === selectedId) || null;
  const replyWindow: ReplyWindow = selectedConversation
    ? getReplyWindow(selectedConversation, now)
    : { applies: false };
  const replyLocked = replyWindow.applies && !replyWindow.open;

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const match = (VIEWS.find((v) => v.key === view) ?? VIEWS[0]).match;
    return conversations.filter(
      (c) =>
        match(c) &&
        (!q ||
          `${c.customer_name ?? ""} ${c.customer_phone} ${c.last_message?.content ?? ""}`
            .toLowerCase()
            .includes(q)),
    );
  }, [conversations, query, view]);

  function selectConversation(id: number) {
    setSelectedId(id);
    setProfileOpen(false);
    setError(null);
  }

  async function handleSend() {
    const token = getToken();
    if (!token || !selectedId || !replyText.trim() || replyLocked) return;
    setSending(true);
    setError(null);
    const text = replyText;
    setReplyText("");
    try {
      await sendReply(token, selectedId, text);
      await loadMessages(selectedId);
      await loadConversations();
      notifyWorkQueueChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to send. Please try again.");
      setReplyText(text);
    } finally {
      setSending(false);
    }
  }

  async function handleTakeover() {
    const token = getToken();
    if (!token || !selectedId) return;
    await takeoverConversation(token, selectedId);
    await loadConversations();
    notifyWorkQueueChanged();
  }

  async function handleHandback() {
    const token = getToken();
    if (!token || !selectedId) return;
    await handbackConversation(token, selectedId);
    await loadConversations();
    notifyWorkQueueChanged();
  }

  if (loading) return <PageLoader />;

  const humanCount = conversations.filter((c) => c.assignee_type === "human").length;

  return (
    <AppShell
      me={me}
      title="Inbox"
      bleed
      actions={
        conversations.length > 0 ? (
          <Badge tone={humanCount > 0 ? "warning" : "neutral"}>
            {humanCount > 0 ? `${humanCount} need${humanCount === 1 ? "s" : ""} you` : "AI handling all"}
          </Badge>
        ) : undefined
      }
    >
      <div className="flex h-full overflow-hidden">
        {/* Conversation list */}
        <aside
          className={cn(
            "flex w-full shrink-0 flex-col border-r border-border bg-surface sm:w-80",
            selectedConversation && "hidden sm:flex",
          )}
        >
          <div className="border-b border-border p-3">
            <div className="relative">
              <SearchIcon
                size={15}
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-subtle"
              />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search conversations"
                className="h-9 w-full rounded-lg border border-border-strong bg-surface-2 pl-9 pr-3 text-[13px] text-fg placeholder:text-fg-subtle outline-none transition-[border,box-shadow] focus:border-accent focus:ring-4 focus:ring-accent/15"
              />
            </div>
            <div className="mt-2 flex gap-1 overflow-x-auto">
              {VIEWS.map((v) => {
                const n = conversations.filter(v.match).length;
                const active = view === v.key;
                return (
                  <button
                    key={v.key}
                    onClick={() => setView(v.key)}
                    className={cn(
                      "shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold transition-colors",
                      active
                        ? "border-accent-border bg-accent-subtle text-accent"
                        : "border-border text-fg-muted hover:bg-surface-2 hover:text-fg",
                    )}
                  >
                    {v.label}
                    {v.key !== "all" && n > 0 && <span className="ml-1 opacity-70">{n}</span>}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto">
            {filtered.length === 0 ? (
              <EmptyState
                icon={<InboxIcon size={20} />}
                title={query || view !== "all" ? "No matches" : "No conversations yet"}
                body={
                  query
                    ? "Try a different name or number."
                    : view !== "all"
                      ? "Nothing in this view right now."
                      : "When a customer messages a connected channel, it shows up here."
                }
              />
            ) : (
              <ul>
                {filtered.map((c) => {
                  const name = c.customer_name || c.customer_phone;
                  const active = selectedId === c.id;
                  return (
                    <li key={c.id}>
                      <button
                        onClick={() => selectConversation(c.id)}
                        className={cn(
                          "relative flex w-full items-start gap-3 border-b border-border/70 px-3.5 py-3 text-left transition-colors",
                          active ? "bg-accent-subtle" : "hover:bg-surface-2",
                        )}
                      >
                        {active && (
                          <span className="absolute inset-y-0 left-0 w-0.5 bg-accent" />
                        )}
                        <Avatar name={name} size="sm" className="mt-0.5" />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-[13px] font-semibold text-fg">
                              {name}
                            </span>
                            <span className="shrink-0 text-[11px] text-fg-subtle">
                              {c.last_message ? formatRelativeTime(c.last_message.created_at) : ""}
                            </span>
                          </div>
                          <div className="mt-1 flex items-center gap-1.5">
                            <ChannelBadge type={c.channel_type} showLabel={false} />
                            {c.assignee_type === "human" && (
                              <Badge tone={c.attention_reason ? "danger" : "warning"}>
                                {c.attention_reason ? "Needs you" : "You"}
                              </Badge>
                            )}
                            {c.open_order_count > 0 && (
                              <Badge tone="success">
                                {c.open_order_count > 1 ? `${c.open_order_count} orders` : "Order"}
                              </Badge>
                            )}
                            {c.has_open_lead && <Badge tone="accent">Lead</Badge>}
                            {(() => {
                              const w = getReplyWindow(c, now);
                              return w.applies && !w.open ? <Badge>Window closed</Badge> : null;
                            })()}
                          </div>
                          {c.last_message && (
                            <p className="mt-1 truncate text-[12px] text-fg-muted">
                              {c.last_message.role === "assistant" && (
                                <span className="text-fg-subtle">You: </span>
                              )}
                              {c.last_message.content}
                            </p>
                          )}
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </aside>

        {/* Thread */}
        <main className="flex min-w-0 flex-1 flex-col bg-canvas">
          {!selectedConversation ? (
            <EmptyState
              className="flex-1"
              icon={<InboxIcon size={22} />}
              title="Select a conversation"
              body="Pick a conversation from the list to read and reply."
            />
          ) : (
            <>
              <div className="flex items-center justify-between gap-3 border-b border-border bg-surface px-4 py-2.5">
                <button
                  onClick={() => setProfileOpen((v) => !v)}
                  className="flex min-w-0 items-center gap-3 rounded-lg px-1.5 py-1 text-left transition-colors hover:bg-surface-2"
                >
                  <Avatar
                    name={selectedConversation.customer_name || selectedConversation.customer_phone}
                    size="sm"
                  />
                  <div className="min-w-0">
                    <p className="truncate text-[13px] font-semibold text-fg">
                      {selectedConversation.customer_name || selectedConversation.customer_phone}
                    </p>
                    <div className="mt-0.5 flex items-center gap-1.5">
                      <ChannelBadge type={selectedConversation.channel_type} />
                      <span className="inline-flex items-center gap-1 text-[11px] font-medium text-fg-muted">
                        {selectedConversation.assignee_type === "human" ? (
                          <>
                            <UserIcon size={12} /> You&apos;re replying
                          </>
                        ) : (
                          <>
                            <SparklesIcon size={12} className="text-accent" /> AI is replying
                          </>
                        )}
                      </span>
                      {replyWindow.applies &&
                        (replyWindow.open ? (
                          <Badge
                            tone={replyWindow.endingSoon ? "warning" : "success"}
                            dot
                            className="font-medium"
                          >
                            Can reply for {replyWindow.timeLeft}
                          </Badge>
                        ) : (
                          <Badge tone="danger" dot className="font-medium">
                            Reply window closed
                          </Badge>
                        ))}
                    </div>
                  </div>
                </button>
                {selectedConversation.assignee_type === "human" ? (
                  <Button size="sm" variant="secondary" onClick={handleHandback}>
                    Hand back to AI
                  </Button>
                ) : (
                  <Button size="sm" onClick={handleTakeover} icon={<UserIcon size={15} />}>
                    Take over
                  </Button>
                )}
              </div>

              {selectedConversation.attention_reason && (
                <div className="flex items-start gap-2 border-b border-border bg-danger-subtle px-4 py-2 text-[12px] font-medium text-danger-text">
                  <AlertIcon size={14} className="mt-px shrink-0" />
                  <span>
                    The AI handed this chat to you and is paused here:{" "}
                    <span className="font-semibold">{selectedConversation.attention_reason}</span>
                  </span>
                </div>
              )}

              <div className="flex flex-1 overflow-hidden">
                <div className="flex flex-1 flex-col overflow-hidden">
                  <div className="flex-1 overflow-y-auto px-4 py-5">
                    <div className="mx-auto flex max-w-2xl flex-col gap-2.5">
                      {messages.map((m) => {
                        const mine = m.role === "assistant";
                        return (
                          <div
                            key={m.id}
                            className={cn("flex", mine ? "justify-end" : "justify-start")}
                          >
                            <div
                              className={cn(
                                "max-w-[78%] rounded-2xl px-3.5 py-2 text-[13px] leading-relaxed shadow-xs",
                                mine
                                  ? "rounded-br-md bg-accent text-accent-fg"
                                  : "rounded-bl-md border border-border-strong bg-elevated text-fg",
                              )}
                            >
                              <p className="whitespace-pre-wrap">{m.content}</p>
                              <p
                                className={cn(
                                  "mt-1 text-[10px]",
                                  mine ? "text-accent-fg/70" : "text-fg-subtle",
                                )}
                              >
                                {formatTime(m.created_at)}
                              </p>
                            </div>
                          </div>
                        );
                      })}
                      <div ref={messagesEndRef} />
                    </div>
                  </div>

                  {error && (
                    <p className="px-4 pb-1.5 text-center text-[12px] font-medium text-danger-text">
                      {error}
                    </p>
                  )}

                  <div className="border-t border-border bg-surface p-3">
                    {replyLocked ? (
                      <p className="mx-auto max-w-2xl rounded-xl border border-border bg-surface-2 px-3.5 py-2.5 text-center text-[12px] text-fg-muted">
                        It&apos;s been more than 24 hours since{" "}
                        {selectedConversation.customer_name || "this customer"} last messaged.
                        Meta only allows replies within 24 hours of the customer&apos;s last
                        message, so you can reply again as soon as they send a new one.
                      </p>
                    ) : (
                    <div className="mx-auto flex max-w-2xl items-end gap-2">
                      <textarea
                        value={replyText}
                        onChange={(e) => setReplyText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && !e.shiftKey) {
                            e.preventDefault();
                            handleSend();
                          }
                        }}
                        placeholder="Type a reply…  (Enter to send, Shift+Enter for a new line)"
                        rows={1}
                        className="max-h-32 flex-1 resize-none rounded-xl border border-border-strong bg-surface-2 px-3.5 py-2.5 text-[13px] text-fg placeholder:text-fg-subtle outline-none transition-[border,box-shadow] focus:border-accent focus:ring-4 focus:ring-accent/15"
                      />
                      <Button
                        onClick={handleSend}
                        loading={sending}
                        disabled={!replyText.trim()}
                        icon={sending ? undefined : <SendIcon size={15} />}
                        aria-label="Send reply"
                      >
                        Send
                      </Button>
                    </div>
                    )}
                  </div>
                </div>

                {profileOpen && (
                  <CustomerProfilePanel
                    conversation={selectedConversation}
                    onClose={() => setProfileOpen(false)}
                  />
                )}
              </div>
            </>
          )}
        </main>
      </div>
    </AppShell>
  );
}

function EmptyState({
  icon,
  title,
  body,
  className = "",
}: {
  icon: React.ReactNode;
  title: string;
  body: string;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-2 px-6 py-14 text-center",
        className,
      )}
    >
      <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-surface-2 text-fg-subtle">
        {icon}
      </span>
      <p className="text-sm font-semibold text-fg">{title}</p>
      <p className="max-w-xs text-[13px] text-fg-muted">{body}</p>
    </div>
  );
}
