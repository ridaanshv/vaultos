import React from 'react';

interface IconProps {
  size?: number;
}

const baseProps = (size: number): React.SVGProps<SVGSVGElement> => ({
  width: size,
  height: size,
  viewBox: '0 0 20 20',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.6,
  strokeLinecap: 'square',
  strokeLinejoin: 'miter',
  'aria-hidden': true,
});

export const VaultMark: React.FC<{ size?: number }> = ({ size = 28 }) => (
  <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
    <rect x="1.5" y="1.5" width="29" height="29" rx="3.5" stroke="var(--accent)" strokeWidth="2" />
    <path d="M7.5 10.5 L12 21.5 L16.5 10.5" stroke="var(--ink-primary)" strokeWidth="2.1" strokeLinecap="square" />
    <rect x="18.5" y="10.5" width="6.5" height="11" rx="1" stroke="var(--accent)" strokeWidth="2" />
  </svg>
);

export const SearchIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <circle cx="8.5" cy="8.5" r="5.5" />
    <path d="M13 13 L17.5 17.5" />
  </svg>
);

export const FolderIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M2.5 5 H8 L10 7 H17.5 V15.5 H2.5 Z" />
  </svg>
);

export const ShieldIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M10 2.5 L16.5 5 V10.5 C16.5 14 13.8 16.5 10 17.8 C6.2 16.5 3.5 14 3.5 10.5 V5 Z" />
  </svg>
);

export const ActivityIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M2.5 10.5 H6 L8.5 4.5 L11.5 15.5 L14 10.5 H17.5" />
  </svg>
);

export const LayersIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M10 3 L17.5 7 L10 11 L2.5 7 Z" />
    <path d="M2.5 11 L10 15 L17.5 11" />
    <path d="M2.5 14.5 L10 18 L17.5 14.5" />
  </svg>
);

export const MenuIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M3 5.5 H17" />
    <path d="M3 10 H17" />
    <path d="M3 14.5 H17" />
  </svg>
);

export const CloseIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M4.5 4.5 L15.5 15.5" />
    <path d="M15.5 4.5 L4.5 15.5" />
  </svg>
);

export const SunIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <circle cx="10" cy="10" r="3.5" />
    <path d="M10 2.5 V4.5 M10 15.5 V17.5 M2.5 10 H4.5 M15.5 10 H17.5 M4.7 4.7 L6.1 6.1 M13.9 13.9 L15.3 15.3 M15.3 4.7 L13.9 6.1 M6.1 13.9 L4.7 15.3" />
  </svg>
);

export const MoonIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M15.5 12.2 A6.2 6.2 0 0 1 7.8 4.5 A6.5 6.5 0 1 0 15.5 12.2 Z" />
  </svg>
);

export const PlusIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M10 4 V16" />
    <path d="M4 10 H16" />
  </svg>
);

export const RefreshIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M16 10 A6 6 0 1 1 14.2 5.7" />
    <path d="M16 3.5 V7 H12.5" />
  </svg>
);

export const UploadIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M10 13.5 V4.5" />
    <path d="M6.5 8 L10 4.5 L13.5 8" />
    <path d="M3.5 13.5 V16.5 H16.5 V13.5" />
  </svg>
);

export const DownloadIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M10 3.5 V12.5" />
    <path d="M6.5 9 L10 12.5 L13.5 9" />
    <path d="M3.5 13.5 V16.5 H16.5 V13.5" />
  </svg>
);

export const ClipboardIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <rect x="4" y="4.5" width="12" height="13" />
    <path d="M7.5 2.5 H12.5 V5.5 H7.5 Z" />
  </svg>
);

export const FileDocIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M4.5 2.5 H12 L15.5 6 V17.5 H4.5 Z" />
    <path d="M12 2.5 V6 H15.5" />
    <path d="M7 10 H13 M7 13.5 H11.5" />
  </svg>
);

export const LinkShareIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M8 12 L12 8" />
    <path d="M6.5 9.5 L4.5 11.5 A2.8 2.8 0 0 0 8.5 15.5 L10.5 13.5" />
    <path d="M13.5 10.5 L15.5 8.5 A2.8 2.8 0 0 0 11.5 4.5 L9.5 6.5" />
  </svg>
);

export const QrIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <rect x="3" y="3" width="5" height="5" />
    <rect x="12" y="3" width="5" height="5" />
    <rect x="3" y="12" width="5" height="5" />
    <path d="M12 12 H14.5 V14.5 H12 Z M15 15 H17 V17" />
  </svg>
);

export const MicIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <rect x="7.5" y="3" width="5" height="8" rx="2.5" />
    <path d="M5 10 A5 5 0 0 0 15 10" />
    <path d="M10 15 V17.5 M7.5 17.5 H12.5" />
  </svg>
);

export const TrashIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M3.5 5.5 H16.5" />
    <path d="M7.5 3 H12.5" />
    <path d="M5.5 5.5 L6.2 17 H13.8 L14.5 5.5" />
  </svg>
);

export const LockIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <rect x="4.5" y="9" width="11" height="8" />
    <path d="M7 9 V6.5 A3 3 0 0 1 13 6.5 V9" />
  </svg>
);

export const TerminalIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <rect x="2.5" y="3.5" width="15" height="13" />
    <path d="M6 8 L9 10.5 L6 13" />
    <path d="M10.5 13 H14" />
  </svg>
);

export const RadarIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <circle cx="10" cy="10" r="7" />
    <circle cx="10" cy="10" r="3.5" />
    <path d="M10 10 L15 5" />
  </svg>
);

export const KeyVaultIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <circle cx="7" cy="10" r="3.5" />
    <path d="M10.5 10 H17.5 V13" />
    <path d="M14.5 10 V12.5" />
  </svg>
);

export const GitBranchIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <circle cx="6" cy="5" r="2" />
    <circle cx="6" cy="15" r="2" />
    <circle cx="14.5" cy="8.5" r="2" />
    <path d="M6 7 V13" />
    <path d="M6 13 C6 10 14.5 11.5 14.5 10.5" />
  </svg>
);

export const BellIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M5 13.5 V9 A5 5 0 0 1 15 9 V13.5 L16.5 15 H3.5 Z" />
    <path d="M8.5 17 H11.5" />
  </svg>
);

export const GlobeIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <circle cx="10" cy="10" r="7" />
    <path d="M3 10 H17" />
    <path d="M10 3 C12.5 5.8 12.5 14.2 10 17 C7.5 14.2 7.5 5.8 10 3 Z" />
  </svg>
);

export const FilterIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <path d="M3 4.5 H17 L12 10.5 V16 L8 14.5 V10.5 Z" />
  </svg>
);

export const MonitorIcon: React.FC<IconProps> = ({ size = 16 }) => (
  <svg {...baseProps(size)}>
    <rect x="2.5" y="3.5" width="15" height="10.5" />
    <path d="M7 16.5 H13" />
    <path d="M10 14 V16.5" />
  </svg>
);
