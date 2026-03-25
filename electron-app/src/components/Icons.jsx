import React from "react";

function SvgIcon({ children, className = "", title, size = 20, strokeWidth = 1.8, ...props }) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? "img" : undefined}
      {...props}
    >
      {title ? <title>{title}</title> : null}
      {children}
    </svg>
  );
}

export function AgentLogoIcon(props) {
  return (
    <SvgIcon {...props} title="AgentForge logo">
      <path d="M12 2.5 19.5 6v8L12 21.5 4.5 14V6L12 2.5Z" />
      <path d="M8.5 10.5v3" />
      <path d="M15.5 10.5v3" />
      <path d="M9.5 8.5 7.5 6.5" />
      <path d="M14.5 8.5 16.5 6.5" />
      <path d="M8.5 15.5c.9.7 2.1 1 3.5 1s2.6-.3 3.5-1" />
      <path d="M10 11.5h0" />
      <path d="M14 11.5h0" />
    </SvgIcon>
  );
}

export function BookIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M5 4.5h10.5A3.5 3.5 0 0 1 19 8v11H8a3 3 0 0 0-3 3V4.5Z" />
      <path d="M8 19h11" />
      <path d="M8 7.5h7" />
      <path d="M8 11h7" />
    </SvgIcon>
  );
}

export function SettingsIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M12 8.5A3.5 3.5 0 1 0 12 15.5A3.5 3.5 0 1 0 12 8.5Z" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06A1.7 1.7 0 0 0 15 19.4a1.7 1.7 0 0 0-1 .6 1.7 1.7 0 0 0-.4 1.07V21a2 2 0 0 1-4 0v-.09A1.7 1.7 0 0 0 9.2 20a1.7 1.7 0 0 0-1-.6 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-.6-1 1.7 1.7 0 0 0-1.07-.4H2.84a2 2 0 0 1 0-4h.09A1.7 1.7 0 0 0 4 9.2a1.7 1.7 0 0 0 .6-1 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 9 4.6c.4-.12.75-.34 1-.6.26-.28.4-.65.4-1.03V2.84a2 2 0 0 1 4 0v.09c0 .38.14.75.4 1.03.25.26.6.48 1 .6.68.22 1.43.09 1.95-.34l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06c-.43.52-.56 1.27-.34 1.95.12.4.34.75.6 1 .28.26.65.4 1.03.4h.09a2 2 0 0 1 0 4h-.09c-.38 0-.75.14-1.03.4-.26.25-.48.6-.6 1Z" />
    </SvgIcon>
  );
}

export function SparkIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="m12 3 1.8 4.7L18.5 9l-4.7 1.3L12 15l-1.8-4.7L5.5 9l4.7-1.3L12 3Z" />
      <path d="m18.5 15 .9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9.9-2.3Z" />
      <path d="m5.5 14 .7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7.7-1.8Z" />
    </SvgIcon>
  );
}

export function LayersIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="m12 3 8 4.5-8 4.5-8-4.5L12 3Z" />
      <path d="m4 12.5 8 4.5 8-4.5" />
      <path d="m4 17 8 4.5 8-4.5" />
    </SvgIcon>
  );
}

export function ActivityIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M3 12h3l2.5-5 5 10 2.5-5H21" />
    </SvgIcon>
  );
}

export function DownloadIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M12 3v12" />
      <path d="m7 10 5 5 5-5" />
      <path d="M5 20h14" />
    </SvgIcon>
  );
}

export function CloseIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M6 6 18 18" />
      <path d="M18 6 6 18" />
    </SvgIcon>
  );
}

export function StopIcon(props) {
  return (
    <SvgIcon {...props}>
      <rect x="5" y="5" width="14" height="14" rx="3" />
    </SvgIcon>
  );
}

export function ClockIcon(props) {
  return (
    <SvgIcon {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5v5l3 2" />
    </SvgIcon>
  );
}

export function FlowIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M5 6h5" />
      <path d="M14 6h5" />
      <path d="M5 18h5" />
      <path d="M14 18h5" />
      <rect x="10" y="4" width="4" height="4" rx="1" />
      <rect x="10" y="16" width="4" height="4" rx="1" />
      <path d="M12 8v8" />
    </SvgIcon>
  );
}

export function KeyIcon(props) {
  return (
    <SvgIcon {...props}>
      <circle cx="8.5" cy="12" r="3.5" />
      <path d="M12 12h9" />
      <path d="M17 12v-2" />
      <path d="M20 12v-2" />
    </SvgIcon>
  );
}

export function BlueprintIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M5 4.5h14v15H5z" />
      <path d="M8 8h8" />
      <path d="M8 12h5" />
      <path d="M8 16h8" />
    </SvgIcon>
  );
}

export function CodeIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="m8 8-4 4 4 4" />
      <path d="m16 8 4 4-4 4" />
      <path d="m13.5 5-3 14" />
    </SvgIcon>
  );
}

export function ShieldCheckIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M12 3 6 5.5v5.4c0 4.1 2.5 7.8 6 9.1 3.5-1.3 6-5 6-9.1V5.5L12 3Z" />
      <path d="m9.5 12 1.8 1.8 3.4-3.6" />
    </SvgIcon>
  );
}

export function PackageIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="m12 3 7 4v10l-7 4-7-4V7l7-4Z" />
      <path d="m12 3 7 4-7 4-7-4 7-4Z" />
      <path d="M12 11v10" />
    </SvgIcon>
  );
}

export function BoltIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="M13 2 5 13h5l-1 9 8-11h-5l1-9Z" />
    </SvgIcon>
  );
}

export function ChevronRightIcon(props) {
  return (
    <SvgIcon {...props}>
      <path d="m9 6 6 6-6 6" />
    </SvgIcon>
  );
}
