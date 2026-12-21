import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement>;

const base = (props: IconProps) => ({
  width: 16,
  height: 16,
  viewBox: "0 0 16 16",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.6,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true,
  ...props,
});

export const ArrowRight = (p: IconProps) => (
  <svg {...base(p)}><path d="M3 8h10M9 4l4 4-4 4" /></svg>
);
export const ArrowLeft = (p: IconProps) => (
  <svg {...base(p)}><path d="M13 8H3M7 4 3 8l4 4" /></svg>
);
export const Check = (p: IconProps) => (
  <svg {...base(p)}><path d="m3.5 8.5 3 3 6-7" /></svg>
);
export const Search = (p: IconProps) => (
  <svg {...base(p)}><circle cx="7" cy="7" r="4.5" /><path d="m10.5 10.5 3 3" /></svg>
);
export const Sun = (p: IconProps) => (
  <svg {...base(p)}>
    <circle cx="8" cy="8" r="3" />
    <path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1" />
  </svg>
);
export const Moon = (p: IconProps) => (
  <svg {...base(p)}><path d="M13.5 9.5A5.5 5.5 0 0 1 6.5 2.5a5.5 5.5 0 1 0 7 7Z" /></svg>
);
export const Sunset = (p: IconProps) => (
  <svg {...base(p)}>
    <path d="M4 11a4 4 0 0 1 8 0M1.5 11h13M3.5 13.5h9M8 2.5V5M3.2 5.7l1.4 1.4M12.8 5.7l-1.4 1.4" />
  </svg>
);
export const Monitor = (p: IconProps) => (
  <svg {...base(p)}><rect x="2" y="3" width="12" height="8" rx="1.5" /><path d="M6 14h4M8 11v3" /></svg>
);
export const Printer = (p: IconProps) => (
  <svg {...base(p)}><path d="M4.5 6V2h7v4M4.5 12H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-1.5" /><path d="M4.5 9.5h7V14h-7z" /></svg>
);
export const Refresh = (p: IconProps) => (
  <svg {...base(p)}><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 2.5V5H11" /></svg>
);
export const Link = (p: IconProps) => (
  <svg {...base(p)}><path d="M7 9a3 3 0 0 0 4.2 0l2-2A3 3 0 0 0 9 2.8l-.6.6M9 7a3 3 0 0 0-4.2 0l-2 2A3 3 0 0 0 7 13.2l.6-.6" /></svg>
);
export const External = (p: IconProps) => (
  <svg {...base(p)}><path d="M9.5 2.5h4v4M13.5 2.5 8 8M12 9.5v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3" /></svg>
);
export const Alert = (p: IconProps) => (
  <svg {...base(p)}><path d="M8 2 1.5 13.5h13L8 2Z" /><path d="M8 6.5v3M8 11.5v.01" /></svg>
);

/** Severity glyphs: shape differs per level so severity never relies on colour alone. */
export const SeverityHigh = (p: IconProps) => (
  <svg {...base({ ...p, strokeWidth: 0 })}><path d="M8 1.5 15 14H1L8 1.5Z" fill="currentColor" /></svg>
);
export const SeverityMedium = (p: IconProps) => (
  <svg {...base({ ...p, strokeWidth: 0 })}><rect x="2.5" y="2.5" width="11" height="11" rx="2" fill="currentColor" transform="rotate(45 8 8)" /></svg>
);
export const SeverityLow = (p: IconProps) => (
  <svg {...base({ ...p, strokeWidth: 0 })}><circle cx="8" cy="8" r="5.5" fill="currentColor" /></svg>
);
export const Stack = (p: IconProps) => (
  <svg {...base(p)}><path d="M8 2 2 5l6 3 6-3-6-3Z" /><path d="m2 8 6 3 6-3M2 11l6 3 6-3" /></svg>
);
export const Close = (p: IconProps) => (
  <svg {...base(p)}><path d="m4 4 8 8M12 4l-8 8" /></svg>
);
export const Lock = (p: IconProps) => (
  <svg {...base(p)}><rect x="3" y="7" width="10" height="7" rx="1.5" /><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" /></svg>
);
export const Globe = (p: IconProps) => (
  <svg {...base(p)}><circle cx="8" cy="8" r="6.25" /><path d="M1.75 8h12.5M8 1.75c1.7 1.8 2.5 3.9 2.5 6.25S9.7 12.45 8 14.25C6.3 12.45 5.5 10.35 5.5 8S6.3 3.55 8 1.75Z" /></svg>
);
export const Shield = (p: IconProps) => (
  <svg {...base(p)}><path d="M8 1.75 3 3.5v4c0 3 2.1 5.4 5 6.75 2.9-1.35 5-3.75 5-6.75v-4L8 1.75Z" /></svg>
);
export const SignOut = (p: IconProps) => (
  <svg {...base(p)}><path d="M6.5 13.5H3.5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1h3M10.5 11l3-3-3-3M13.5 8H6.5" /></svg>
);
export const Copy = (p: IconProps) => (
  <svg {...base(p)}><rect x="5.5" y="5.5" width="8" height="8" rx="1.5" /><path d="M10.5 5.5v-2a1 1 0 0 0-1-1h-6a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2" /></svg>
);
export const Trash = (p: IconProps) => (
  <svg {...base(p)}><path d="M2.5 4.5h11M6.5 4.5v-2h3v2M4 4.5l.7 9h6.6l.7-9" /></svg>
);
export const Pencil = (p: IconProps) => (
  <svg {...base(p)}><path d="M10.5 2.5 13.5 5.5 5.5 13.5H2.5V10.5L10.5 2.5Z" /></svg>
);
export const Bell = (p: IconProps) => (
  <svg {...base(p)}><path d="M4 11.5V7.5a4 4 0 0 1 8 0v4l1 1.5H3l1-1.5ZM6.5 14a1.5 1.5 0 0 0 3 0" /></svg>
);
export const Clock = (p: IconProps) => (
  <svg {...base(p)}><circle cx="8" cy="8" r="6.25" /><path d="M8 4.5V8l2.5 1.5" /></svg>
);
export const Grid = (p: IconProps) => (
  <svg {...base(p)}><rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1" /><rect x="9" y="2.5" width="4.5" height="4.5" rx="1" /><rect x="2.5" y="9" width="4.5" height="4.5" rx="1" /><rect x="9" y="9" width="4.5" height="4.5" rx="1" /></svg>
);
export const Key = (p: IconProps) => (
  <svg {...base(p)}><circle cx="5.5" cy="10.5" r="3" /><path d="m7.6 8.4 5.9-5.9M11.5 4.5l1.5 1.5M9.75 6.25l1.25 1.25" /></svg>
);
export const Pulse = (p: IconProps) => (
  <svg {...base(p)}><path d="M1.5 8.5h3l1.75-4.5 3.5 8 1.75-3.5h3" /></svg>
);
export const Code = (p: IconProps) => (
  <svg {...base(p)}><path d="M5.5 4.5 2 8l3.5 3.5M10.5 4.5 14 8l-3.5 3.5" /></svg>
);
export const Mail = (p: IconProps) => (
  <svg {...base(p)}><rect x="2" y="3.5" width="12" height="9" rx="1.5" /><path d="m2.5 4.5 5.5 4.25 5.5-4.25" /></svg>
);
export const Newspaper = (p: IconProps) => (
  <svg {...base(p)}><path d="M3.5 3h8v9.5a1 1 0 0 0 1 1h-8a1 1 0 0 1-1-1z" /><path d="M11.5 6h1.5v6.5a1 1 0 0 1-1 1" /><path d="M5.5 5.5h4M5.5 8h4M5.5 10.5h2.5" /></svg>
);
export const Presentation = (p: IconProps) => (
  <svg {...base(p)}><rect x="2" y="2.5" width="12" height="8.5" rx="1" /><path d="M8 11v2.5M5.5 14h5M5 8l2-2 1.5 1.5L11 5" /></svg>
);
export const Table = (p: IconProps) => (
  <svg {...base(p)}><rect x="2.5" y="2.5" width="11" height="11" rx="1.5" /><path d="M2.5 6.5h11M2.5 10h11M6.5 6.5v7" /></svg>
);
export const User = (p: IconProps) => (
  <svg {...base(p)}><circle cx="8" cy="5.5" r="2.75" /><path d="M2.75 13.5c.6-2.4 2.7-4 5.25-4s4.65 1.6 5.25 4" /></svg>
);
export const Chat = (p: IconProps) => (
  <svg {...base(p)}><path d="M3 3.5h10a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H7l-3 2.5v-2.5H3a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1z" /><path d="M5.5 7.5h5" /></svg>
);
/** GitHub's mark (filled, in the text colour). */
export const GitHub = (p: IconProps) => (
  <svg width={18} height={18} viewBox="0 0 16 16" fill="currentColor" aria-hidden {...p}>
    <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
  </svg>
);
/** Google's "G", in its own colours (as on Google's sign-in buttons). */
export const GoogleG = (p: IconProps) => (
  <svg width={18} height={18} viewBox="0 0 48 48" aria-hidden {...p}>
    <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
    <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
    <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
    <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
  </svg>
);
