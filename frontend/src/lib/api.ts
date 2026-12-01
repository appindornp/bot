export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      // response wasn't JSON — fall back to statusText
    }
    throw new ApiError(detail);
  }
  return res.json();
}

function authHeaders(token: string): Record<string, string> {
  return { Authorization: `Bearer ${token}` };
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export interface Me {
  id: number;
  email: string;
  name: string;
  role: string;
  client_id: number | null;
  client_name: string | null;
}

export interface Channel {
  id: number;
  type: string;
  external_id: string;
  display_name: string | null;
  created_at: string;
}

export interface MessagePreview {
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export interface Conversation {
  id: number;
  channel_type: string;
  customer_name: string | null;
  customer_phone: string;
  status: string;
  assignee_type: "ai" | "human";
  assigned_user_id: number | null;
  // Meta channels only accept free-form replies within 24h of the
  // customer's last message (see backend app/whatsapp_policy.py).
  reply_window_open: boolean;
  reply_window_expires_at: string | null;
  // Why the bot handed this chat to the team (request_human), if it did.
  attention_reason: string | null;
  open_order_count: number;
  has_open_lead: boolean;
  created_at: string;
  updated_at: string;
  last_message: MessagePreview | null;
}

export interface WhatsAppUsage {
  month: string;
  service_sent: number;
  service_limit: number | null; // -1 = unlimited, 0 = blocked
  meta_free_service_messages: number;
  service_free_remaining: number;
  template_sent: number;
  template_limit: number | null; // 0 = business-initiated messages off
  billable_reported_by_meta: number;
}

export interface Message {
  id: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export type OrderStatus = "confirmed" | "dispatched" | "delivered" | "refused" | "returned" | "cancelled";

export interface OrderItem {
  name: string;
  variant?: string;
  quantity: number;
  unit_price?: number;
}

export interface Order {
  id: number;
  conversation_id: number;
  customer_phone: string;
  customer_name: string | null;
  summary: string;
  items: OrderItem[];
  delivery_phone: string | null;
  delivery_address: string | null;
  payment_method: "cod" | "prepaid" | null;
  delivery_charge: number | null;
  total: number | null;
  status: OrderStatus;
  // COD orders this same customer refused/returned before — a dispatch risk.
  customer_refusal_count: number;
  channel_type: string;
  seen: boolean;
  created_at: string;
  updated_at: string;
}

export type LeadStatus = "new" | "contacted" | "converted" | "lost";

export interface Lead {
  id: number;
  conversation_id: number;
  customer_phone: string;
  customer_name: string | null;
  interest: string;
  contact_phone: string | null;
  notes: string | null;
  status: LeadStatus;
  channel_type: string;
  seen: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkQueueSummary {
  new_orders: number;
  new_leads: number;
  needs_human: number;
  to_dispatch: number;
  out_for_delivery: number;
  open_leads: number;
  delivered_this_month: number;
  delivered_value_this_month: number;
}

export function signup(data: { business_name: string; name: string; email: string; password: string }) {
  return request<TokenResponse>("/api/auth/signup", { method: "POST", body: JSON.stringify(data) });
}

export function login(data: { email: string; password: string }) {
  return request<TokenResponse>("/api/auth/login", { method: "POST", body: JSON.stringify(data) });
}

export function getMe(token: string) {
  return request<Me>("/api/auth/me", { headers: authHeaders(token) });
}

export function getChannels(token: string) {
  return request<Channel[]>("/api/channels", { headers: authHeaders(token) });
}

export function disconnectChannel(token: string, channelId: number) {
  return request<{ status: string }>(`/api/channels/${channelId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export function startFacebookOauth(token: string) {
  return request<{ redirect_url: string }>("/api/meta/oauth/start", { headers: authHeaders(token) });
}

export function startInstagramOauth(token: string) {
  return request<{ redirect_url: string }>("/api/instagram/oauth/start", { headers: authHeaders(token) });
}

export function getWhatsAppOauthConfig(token: string) {
  return request<{ app_id: string; config_id: string; graph_api_version: string }>("/api/whatsapp/oauth/config", {
    headers: authHeaders(token),
  });
}

export function connectWhatsAppCloud(
  token: string,
  data: { code: string; waba_id: string; phone_number_id: string | null; coexistence: boolean },
) {
  return request<{ status: string; display_name: string | null }>("/api/whatsapp/oauth/callback", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(data),
  });
}

export function getWhatsAppUsage(token: string) {
  return request<WhatsAppUsage>("/api/whatsapp/usage", { headers: authHeaders(token) });
}

export function getConversations(token: string) {
  return request<Conversation[]>("/api/conversations", { headers: authHeaders(token) });
}

export function getMessages(token: string, conversationId: number) {
  return request<Message[]>(`/api/conversations/${conversationId}/messages`, { headers: authHeaders(token) });
}

export function getConversationOrders(token: string, conversationId: number) {
  return request<Order[]>(`/api/conversations/${conversationId}/orders`, { headers: authHeaders(token) });
}

export function sendReply(token: string, conversationId: number, text: string) {
  return request<{ status: string }>(`/api/conversations/${conversationId}/reply`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ text }),
  });
}

export function takeoverConversation(token: string, conversationId: number) {
  return request<{ status: string }>(`/api/conversations/${conversationId}/takeover`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function handbackConversation(token: string, conversationId: number) {
  return request<{ status: string }>(`/api/conversations/${conversationId}/handback`, {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function getOrders(token: string, status?: OrderStatus) {
  const qs = status ? `?status=${status}&limit=500` : "?limit=500";
  return request<Order[]>(`/api/orders${qs}`, { headers: authHeaders(token) });
}

export function updateOrder(
  token: string,
  orderId: number,
  data: Partial<{ status: OrderStatus; seen: boolean; delivery_address: string; delivery_phone: string; total: number }>,
) {
  return request<Order>(`/api/orders/${orderId}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(data),
  });
}

export function getLeads(token: string, status?: LeadStatus) {
  const qs = status ? `?status=${status}&limit=500` : "?limit=500";
  return request<Lead[]>(`/api/leads${qs}`, { headers: authHeaders(token) });
}

export function updateLead(
  token: string,
  leadId: number,
  data: Partial<{ status: LeadStatus; seen: boolean; notes: string; contact_phone: string }>,
) {
  return request<Lead>(`/api/leads/${leadId}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(data),
  });
}

export function markAllSeen(token: string, kind: "orders" | "leads") {
  return request<{ updated: number }>("/api/work-queue/mark-seen", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ kind }),
  });
}

export function getWorkQueueSummary(token: string) {
  return request<WorkQueueSummary>("/api/work-queue/summary", { headers: authHeaders(token) });
}
