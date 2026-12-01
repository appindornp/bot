"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import AppShell from "@/components/AppShell";
import ChannelBadge from "@/components/ChannelBadge";
import Button from "@/components/ui/Button";
import { Card, CardHeader, CardBody } from "@/components/ui/Card";
import Alert from "@/components/ui/Alert";
import { PageLoader } from "@/components/ui/Spinner";
import { LinkBrokenIcon } from "@/components/ui/icons";
import {
  getMe,
  getChannels,
  disconnectChannel,
  startFacebookOauth,
  startInstagramOauth,
  getWhatsAppOauthConfig,
  connectWhatsAppCloud,
  getWhatsAppUsage,
  ApiError,
  Me,
  Channel,
  WhatsAppUsage,
} from "@/lib/api";
import { openOAuthPopup } from "@/lib/oauthPopup";
import { startWhatsAppEmbeddedSignup } from "@/lib/whatsappEmbeddedSignup";
import { clearToken, getToken } from "@/lib/auth";
import { formatDate } from "@/lib/time";

type Banner = { kind: "success" | "error"; text: string };
type ConnectingPlatform = "facebook" | "instagram" | "whatsapp";

export default function DashboardPage() {
  const router = useRouter();

  const [me, setMe] = useState<Me | null>(null);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [usage, setUsage] = useState<WhatsAppUsage | null>(null);
  const [loading, setLoading] = useState(true);
  const [banner, setBanner] = useState<Banner | null>(null);
  const [connectingPlatform, setConnectingPlatform] = useState<ConnectingPlatform | null>(null);
  const [disconnectingId, setDisconnectingId] = useState<number | null>(null);

  const load = useCallback(async () => {
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    try {
      const [meData, channelsData] = await Promise.all([getMe(token), getChannels(token)]);
      setMe(meData);
      setChannels(channelsData);
      if (channelsData.some((c) => c.type === "whatsapp_cloud")) {
        // Non-critical: a failure here shouldn't log the user out.
        getWhatsAppUsage(token).then(setUsage).catch(() => setUsage(null));
      } else {
        setUsage(null);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        clearToken();
        router.replace("/login");
      }
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleConnect(platform: "facebook" | "instagram") {
    const token = getToken();
    if (!token) return;
    setBanner(null);
    setConnectingPlatform(platform);
    try {
      const { redirect_url } =
        platform === "facebook" ? await startFacebookOauth(token) : await startInstagramOauth(token);
      const result = await openOAuthPopup(redirect_url);
      if (result.success) {
        setBanner({
          kind: "success",
          text: `Connected ${result.connected} channel${result.connected === 1 ? "" : "s"} from ${
            platform === "facebook" ? "Facebook" : "Instagram"
          }.`,
        });
        await load();
      } else {
        setBanner({ kind: "error", text: result.error || "Connection failed." });
      }
    } catch (err) {
      setBanner({ kind: "error", text: err instanceof Error ? err.message : "Something went wrong." });
    } finally {
      setConnectingPlatform(null);
    }
  }

  // WhatsApp Cloud API's "Embedded Signup" isn't a redirect-based OAuth
  // flow like Facebook/Instagram above — it's a Facebook JS SDK popup (see
  // lib/whatsappEmbeddedSignup.ts), so it needs its own handler rather than
  // going through openOAuthPopup.
  async function handleConnectWhatsApp() {
    const token = getToken();
    if (!token) return;
    setBanner(null);
    setConnectingPlatform("whatsapp");
    try {
      const config = await getWhatsAppOauthConfig(token);
      const { code, wabaId, phoneNumberId, coexistence } = await startWhatsAppEmbeddedSignup(
        config.app_id,
        config.config_id,
        config.graph_api_version,
      );
      const result = await connectWhatsAppCloud(token, {
        code,
        waba_id: wabaId,
        phone_number_id: phoneNumberId,
        coexistence,
      });
      setBanner({
        kind: "success",
        text: `Connected WhatsApp${result.display_name ? ` (${result.display_name})` : ""}.`,
      });
      await load();
    } catch (err) {
      setBanner({ kind: "error", text: err instanceof Error ? err.message : "Something went wrong." });
    } finally {
      setConnectingPlatform(null);
    }
  }

  async function handleDisconnect(channel: Channel) {
    const token = getToken();
    if (!token) return;
    if (
      !window.confirm(
        `Disconnect ${channel.type} (${channel.display_name || channel.external_id})? You'll need to reconnect it to receive messages on it again.`,
      )
    ) {
      return;
    }
    setBanner(null);
    setDisconnectingId(channel.id);
    try {
      await disconnectChannel(token, channel.id);
      await load();
    } catch (err) {
      setBanner({ kind: "error", text: err instanceof Error ? err.message : "Failed to disconnect." });
    } finally {
      setDisconnectingId(null);
    }
  }

  if (loading) return <PageLoader />;

  return (
    <AppShell me={me} title="Settings">
      <div className="space-y-6">
        <div>
          <h2 className="text-lg font-extrabold tracking-tight text-fg">Channels</h2>
          <p className="mt-1 text-sm text-fg-muted">
            Manage how {me?.client_name ?? "your business"} reaches customers.
          </p>
        </div>

        {banner && <Alert kind={banner.kind}>{banner.text}</Alert>}

        <Card>
          <CardHeader
            title="Connected channels"
            action={
              <>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={handleConnectWhatsApp}
                  loading={connectingPlatform === "whatsapp"}
                  disabled={connectingPlatform !== null}
                >
                  Connect WhatsApp
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => handleConnect("facebook")}
                  loading={connectingPlatform === "facebook"}
                  disabled={connectingPlatform !== null}
                >
                  Connect Facebook
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => handleConnect("instagram")}
                  loading={connectingPlatform === "instagram"}
                  disabled={connectingPlatform !== null}
                >
                  Connect Instagram
                </Button>
              </>
            }
          />
          <CardBody className="p-0">
            {channels.length === 0 ? (
              <div className="flex flex-col items-center gap-2 px-5 py-12 text-center">
                <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-surface-2 text-fg-subtle">
                  <LinkBrokenIcon size={20} />
                </span>
                <p className="text-sm font-semibold text-fg">No channels connected</p>
                <p className="max-w-xs text-[13px] text-fg-muted">
                  Connect WhatsApp, Facebook, or Instagram above to start receiving messages in your inbox.
                </p>
              </div>
            ) : (
              <ul className="divide-y divide-border">
                {channels.map((c) => (
                  <li
                    key={c.id}
                    className="flex items-center justify-between gap-4 px-5 py-3.5"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <ChannelBadge type={c.type} />
                      <div className="min-w-0">
                        <p className="truncate text-[13px] text-fg">
                          {c.display_name ? (
                            c.type === "instagram" ? `@${c.display_name}` : c.display_name
                          ) : (
                            <span className="font-mono">{c.external_id}</span>
                          )}
                        </p>
                        <p className="truncate text-[11px] text-fg-subtle">
                          Connected {formatDate(c.created_at)}
                          {c.display_name && (
                            <>
                              {" · "}
                              <span className="font-mono">{c.external_id}</span>
                            </>
                          )}
                        </p>
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => handleDisconnect(c)}
                      loading={disconnectingId === c.id}
                      disabled={disconnectingId !== null}
                      className="text-danger-text hover:bg-danger-subtle hover:text-danger-text"
                    >
                      Disconnect
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>

        {usage && <WhatsAppUsageCard usage={usage} />}

        <Card>
          <CardHeader title="Account" description="Your profile and workspace details." />
          <CardBody>
            <dl className="grid gap-x-6 gap-y-4 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-[12px] font-semibold uppercase tracking-wide text-fg-subtle">
                  Business
                </dt>
                <dd className="mt-1 text-fg">{me?.client_name ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-[12px] font-semibold uppercase tracking-wide text-fg-subtle">
                  Your name
                </dt>
                <dd className="mt-1 text-fg">{me?.name ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-[12px] font-semibold uppercase tracking-wide text-fg-subtle">
                  Email
                </dt>
                <dd className="mt-1 text-fg">{me?.email ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-[12px] font-semibold uppercase tracking-wide text-fg-subtle">
                  Role
                </dt>
                <dd className="mt-1 capitalize text-fg">{me?.role ?? "—"}</dd>
              </div>
            </dl>
          </CardBody>
        </Card>
      </div>
    </AppShell>
  );
}

function WhatsAppUsageCard({ usage }: { usage: WhatsAppUsage }) {
  const limit = usage.service_limit;
  const unlimited = limit === null || limit < 0;
  const used = usage.service_sent;
  const pct = unlimited || !limit ? (limit === 0 ? 100 : 0) : Math.min(100, (used / limit) * 100);
  const reached = !unlimited && used >= (limit ?? 0);
  const tone = reached ? "bg-danger" : pct >= 80 ? "bg-warning" : "bg-success";
  const monthLabel = new Date(`${usage.month}-01T00:00:00Z`).toLocaleDateString([], {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
  const templatesOff = !usage.template_limit;

  return (
    <Card>
      <CardHeader
        title="WhatsApp usage"
        description={`Replies sent in ${monthLabel}. Resets on the 1st of each month.`}
      />
      <CardBody className="space-y-4">
        <div>
          <div className="flex items-baseline justify-between gap-3">
            <p className="text-[13px] font-semibold text-fg">Replies this month</p>
            <p className="text-[13px] tabular-nums text-fg-muted">
              <span className="font-semibold text-fg">{used.toLocaleString()}</span>
              {unlimited ? " sent" : ` / ${limit!.toLocaleString()}`}
            </p>
          </div>
          {!unlimited && (
            <div
              className="mt-2 h-2 w-full overflow-hidden rounded-full bg-surface-2"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={limit!}
              aria-valuenow={used}
              aria-label="WhatsApp replies used this month"
            >
              <div className={`h-full rounded-full ${tone} transition-[width]`} style={{ width: `${pct}%` }} />
            </div>
          )}
          <p className="mt-2 text-[12px] text-fg-muted">
            {reached
              ? "Monthly limit reached — the AI and the inbox won't send WhatsApp replies until next month."
              : "Replies to customers who messaged you in the last 24 hours. These are within your free allowance."}
          </p>
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-border pt-4">
          <div>
            <p className="text-[13px] font-semibold text-fg">Business-initiated messages</p>
            <p className="mt-0.5 text-[12px] text-fg-muted">
              {templatesOff
                ? "Off — you can only reply to customers who message you first, so there are no Meta charges."
                : `${usage.template_sent.toLocaleString()} / ${usage.template_limit} sent this month (billed by Meta).`}
            </p>
          </div>
          <span
            className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
              templatesOff ? "bg-surface-2 text-fg-muted" : "bg-warning-subtle text-warning-text"
            }`}
          >
            {templatesOff ? "Off" : "On"}
          </span>
        </div>
      </CardBody>
    </Card>
  );
}
