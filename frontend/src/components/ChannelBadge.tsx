import type { ReactNode } from "react";

const CHANNEL_STYLES: Record<string, { label: string; className: string }> = {
  whatsapp: { label: "WhatsApp", className: "bg-[#25D366] text-white" },
  // Same badge as "whatsapp" (WAWP) — the underlying integration differs
  // (Meta's own Cloud API vs a third-party BSP) but a business owner has
  // no reason to care about that distinction in the UI.
  whatsapp_cloud: { label: "WhatsApp", className: "bg-[#25D366] text-white" },
  messenger: { label: "Messenger", className: "bg-[#1877F2] text-white" },
  instagram: { label: "Instagram", className: "bg-gradient-to-tr from-[#f9ce34] via-[#ee2a7b] to-[#6228d7] text-white" },
};

// Minimal inline glyphs — good enough to read at badge size without pulling
// in an icon library for three logos.
const ICONS: Record<string, ReactNode> = {
  whatsapp: (
    <svg viewBox="0 0 24 24" fill="currentColor" className="h-3 w-3">
      <path d="M12.04 2C6.58 2 2.13 6.45 2.13 11.91c0 1.75.46 3.45 1.32 4.95L2.05 22l5.25-1.38a9.9 9.9 0 0 0 4.74 1.21h.01c5.46 0 9.91-4.45 9.91-9.91 0-2.65-1.03-5.14-2.9-7.01A9.82 9.82 0 0 0 12.04 2zm5.8 14.16c-.24.68-1.4 1.3-1.93 1.35-.5.05-1.02.27-3.4-.71-2.88-1.19-4.73-4.09-4.87-4.28-.14-.19-1.17-1.55-1.17-2.96s.73-2.1.99-2.39c.26-.29.56-.36.75-.36h.53c.17 0 .4-.03.61.47.24.57.79 1.98.86 2.13.07.14.11.31.02.5-.09.19-.14.31-.27.48-.14.17-.29.37-.41.5-.14.14-.28.29-.12.57.16.29.72 1.2 1.55 1.94 1.06.95 1.96 1.24 2.24 1.38.29.14.46.12.63-.07.17-.19.71-.83.9-1.11.19-.29.38-.24.63-.14.26.1 1.65.78 1.93.92.29.14.48.21.55.33.07.12.07.68-.17 1.36z"/>
    </svg>
  ),
  messenger: (
    <svg viewBox="0 0 24 24" fill="currentColor" className="h-3 w-3">
      <path d="M12 2C6.48 2 2 6.15 2 11.27c0 2.91 1.44 5.5 3.7 7.2V22l3.38-1.86c.9.25 1.86.38 2.86.38 5.52 0 10-4.15 10-9.27S17.52 2 12 2zm1 12.5-2.55-2.72-4.98 2.72 5.48-5.82 2.6 2.72 4.9-2.72L13 14.5z"/>
    </svg>
  ),
  instagram: (
    <svg viewBox="0 0 24 24" fill="currentColor" className="h-3 w-3">
      <path d="M12 2c-2.72 0-3.06.01-4.13.06-1.06.05-1.79.22-2.43.47-.66.26-1.22.6-1.77 1.15-.55.55-.89 1.11-1.15 1.77-.25.64-.42 1.37-.47 2.43C2 8.94 2 9.28 2 12s.01 3.06.06 4.13c.05 1.06.22 1.79.47 2.43.26.66.6 1.22 1.15 1.77.55.55 1.11.89 1.77 1.15.64.25 1.37.42 2.43.47C8.94 22 9.28 22 12 22s3.06-.01 4.13-.06c1.06-.05 1.79-.22 2.43-.47.66-.26 1.22-.6 1.77-1.15.55-.55.89-1.11 1.15-1.77.25-.64.42-1.37.47-2.43.05-1.07.06-1.41.06-4.13s-.01-3.06-.06-4.13c-.05-1.06-.22-1.79-.47-2.43a4.9 4.9 0 0 0-1.15-1.77 4.9 4.9 0 0 0-1.77-1.15c-.64-.25-1.37-.42-2.43-.47C15.06 2.01 14.72 2 12 2zm0 1.8c2.67 0 2.99.01 4.04.06.98.04 1.5.21 1.86.35.47.18.8.4 1.15.75.35.35.57.68.75 1.15.14.36.31.88.35 1.86.05 1.05.06 1.37.06 4.04s-.01 2.99-.06 4.04c-.04.98-.21 1.5-.35 1.86-.18.47-.4.8-.75 1.15-.35.35-.68.57-1.15.75-.36.14-.88.31-1.86.35-1.05.05-1.37.06-4.04.06s-2.99-.01-4.04-.06c-.98-.04-1.5-.21-1.86-.35a3.1 3.1 0 0 1-1.15-.75 3.1 3.1 0 0 1-.75-1.15c-.14-.36-.31-.88-.35-1.86-.05-1.05-.06-1.37-.06-4.04s.01-2.99.06-4.04c.04-.98.21-1.5.35-1.86.18-.47.4-.8.75-1.15.35-.35.68-.57 1.15-.75.36-.14.88-.31 1.86-.35 1.05-.05 1.37-.06 4.04-.06zM12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zm0 8.2a3.2 3.2 0 1 1 0-6.4 3.2 3.2 0 0 1 0 6.4zm5.2-8.4a1.17 1.17 0 1 1-2.34 0 1.17 1.17 0 0 1 2.34 0z"/>
    </svg>
  ),
};
ICONS.whatsapp_cloud = ICONS.whatsapp;

export default function ChannelBadge({
  type,
  showLabel = true,
  className = "",
}: {
  type: string;
  showLabel?: boolean;
  className?: string;
}) {
  const style = CHANNEL_STYLES[type] || { label: type, className: "bg-gray-400 text-white" };
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[11px] font-semibold tracking-tight ${style.className} ${className}`}
    >
      {ICONS[type]}
      {showLabel && style.label}
    </span>
  );
}
