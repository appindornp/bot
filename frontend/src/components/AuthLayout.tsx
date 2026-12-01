import type { ReactNode } from "react";
import Avatar from "@/components/Avatar";
import { SparklesIcon, InboxIcon, CheckCircleIcon } from "@/components/ui/icons";

const POINTS = [
  { Icon: InboxIcon, text: "One inbox for WhatsApp, Messenger & Instagram" },
  { Icon: SparklesIcon, text: "AI replies to customers instantly, day and night" },
  { Icon: CheckCircleIcon, text: "Step in and take over any conversation in one click" },
];

export default function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer: ReactNode;
}) {
  return (
    <div className="flex min-h-screen w-full flex-col overflow-x-hidden bg-canvas lg:flex-row">
      {/* Brand panel */}
      <div className="relative hidden overflow-hidden bg-accent p-10 xl:p-14 lg:flex lg:w-[52%] lg:flex-col lg:justify-between">
        <div
          className="pointer-events-none absolute inset-0"
          style={{
            background:
              "radial-gradient(55rem 38rem at 12% -5%, rgba(255,255,255,0.32), transparent 55%), radial-gradient(48rem 40rem at 108% 108%, rgba(12,10,40,0.45), transparent 60%)",
          }}
        />
        <div
          className="pointer-events-none absolute inset-0 opacity-[0.12]"
          style={{
            backgroundImage:
              "linear-gradient(rgba(255,255,255,0.6) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.6) 1px, transparent 1px)",
            backgroundSize: "44px 44px",
            maskImage: "radial-gradient(60rem 60rem at 30% 20%, black, transparent 75%)",
          }}
        />

        <div className="relative flex items-center gap-2.5 text-accent-fg">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-white/15 text-lg font-extrabold backdrop-blur">
            B
          </span>
          <span className="text-[15px] font-bold">Order Bot Portal</span>
        </div>

        <div className="relative max-w-md">
          <h2 className="text-[2rem] font-extrabold leading-[1.15] text-balance text-accent-fg">
            Your customer inbox, on autopilot.
          </h2>
          <p className="mt-3 text-sm leading-relaxed text-accent-fg/75">
            Automate the replies that don&apos;t need you — and stay one tap away from
            the ones that do.
          </p>

          {/* Floating conversation preview */}
          <div className="mt-8 w-full max-w-sm rounded-2xl border border-white/15 bg-white/10 p-3.5 shadow-lg backdrop-blur-md">
            <div className="flex items-center gap-2.5">
              <Avatar name="Priya K" size="sm" className="ring-white/20" />
              <div className="min-w-0">
                <p className="text-[12px] font-semibold text-accent-fg">Priya K.</p>
                <p className="text-[10px] text-accent-fg/60">WhatsApp · just now</p>
              </div>
            </div>
            <div className="mt-3 space-y-2">
              <p className="w-fit max-w-[85%] rounded-xl rounded-bl-sm bg-white/20 px-3 py-1.5 text-[12px] text-accent-fg">
                Do you have the blue tote in stock?
              </p>
              <p className="ml-auto w-fit max-w-[85%] rounded-xl rounded-br-sm bg-white px-3 py-1.5 text-[12px] font-medium text-accent">
                Yes! 2 left. Want me to reserve one for you?
              </p>
            </div>
            <p className="mt-2.5 flex items-center gap-1 text-[10px] font-semibold text-accent-fg/60">
              <SparklesIcon size={11} /> Answered by AI in 0.8s
            </p>
          </div>

          <ul className="mt-8 space-y-3">
            {POINTS.map(({ Icon, text }) => (
              <li key={text} className="flex items-center gap-3 text-[13px] text-accent-fg/90">
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/15 backdrop-blur">
                  <Icon size={15} />
                </span>
                {text}
              </li>
            ))}
          </ul>
        </div>

        <p className="relative text-xs text-accent-fg/55">
          © {new Date().getFullYear()} Order Bot Portal
        </p>
      </div>

      {/* Form panel */}
      <div className="relative flex min-w-0 flex-1 items-center justify-center bg-surface px-5 py-10 sm:px-8">
        <div className="w-full max-w-sm">
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-accent text-lg font-extrabold text-accent-fg">
              B
            </span>
            <span className="text-[15px] font-bold text-fg">Order Bot Portal</span>
          </div>

          <h1 className="text-2xl font-extrabold tracking-tight text-fg">{title}</h1>
          <p className="mt-1.5 text-sm text-fg-muted">{subtitle}</p>

          <div className="mt-7">{children}</div>

          <p className="mt-6 text-center text-[13px] text-fg-muted">{footer}</p>
        </div>
      </div>
    </div>
  );
}
