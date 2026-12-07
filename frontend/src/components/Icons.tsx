// Small stroke icons (24px grid, currentColor) for the sidebar. Drawn inline so there's no icon
// dependency to add.
import type { ReactNode } from "react";

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {children}
    </svg>
  );
}

export const IconDashboard = () => (
  <Icon>
    <rect x="3" y="3" width="7.5" height="9" rx="2" />
    <rect x="13.5" y="3" width="7.5" height="5.5" rx="2" />
    <rect x="13.5" y="11.5" width="7.5" height="9.5" rx="2" />
    <rect x="3" y="15" width="7.5" height="6" rx="2" />
  </Icon>
);
export const IconHoldings = () => (
  <Icon>
    <path d="M21 12a9 9 0 1 1-9-9v9z" />
    <path d="M15 3.5A9 9 0 0 1 20.5 9H15z" />
  </Icon>
);
export const IconTransactions = () => (
  <Icon>
    <path d="M7 4v16M3.5 16.5 7 20l3.5-3.5" />
    <path d="M17 20V4m-3.5 3.5L17 4l3.5 3.5" />
  </Icon>
);
export const IconTax = () => (
  <Icon>
    <path d="M6 3h12v18l-3-2-3 2-3-2-3 2z" />
    <path d="M9.5 14.5 14.5 8.5" />
    <circle cx="9.5" cy="9" r="0.6" fill="currentColor" />
    <circle cx="14.5" cy="14" r="0.6" fill="currentColor" />
  </Icon>
);
export const IconInsights = () => (
  <Icon>
    <path d="M3 17l5.5-5.5 4 4L21 7" />
    <path d="M15 7h6v6" />
  </Icon>
);
export const IconImport = () => (
  <Icon>
    <path d="M12 3v12m-4.5-4.5L12 15l4.5-4.5" />
    <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
  </Icon>
);
export const IconSignOut = () => (
  <Icon>
    <path d="M14 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4" />
    <path d="M10 16l-4-4 4-4M6 12h10" />
  </Icon>
);
