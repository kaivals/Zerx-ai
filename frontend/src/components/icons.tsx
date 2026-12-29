/** Line icons for the app shell (24px grid, 1.7 stroke, currentColor). */
const P = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round' } as const

const paths: Record<string, JSX.Element> = {
  chat: <path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.2A8 8 0 1 1 20 12Z" />,
  search: <><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4.2-4.2" /></>,
  tasks: <><rect x="4" y="4" width="16" height="16" rx="3" /><path d="m8.5 12 2.3 2.3 4.7-4.6" /></>,
  bulb: <><path d="M9 18h6M10 21h4" /><path d="M12 3a6 6 0 0 0-3.6 10.8c.7.5 1.1 1.3 1.1 2.2h5c0-.9.4-1.7 1.1-2.2A6 6 0 0 0 12 3Z" /></>,
  plug: <><path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0V8ZM12 16v5" /></>,
  chart: <path d="M5 20V11M10 20V5M15 20v-7M20 20V8" />,
  key: <><circle cx="8" cy="15" r="4" /><path d="m11 12 8.5-8.5M16 7l2 2M14 9l1.5 1.5" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  owl: <><circle cx="8.5" cy="11" r="2.6" /><circle cx="15.5" cy="11" r="2.6" /><path d="M12 13.5 11 15h2l-1-1.5M5 5l2.5 3M19 5l-2.5 3M5 9.5V15a7 7 0 0 0 14 0V9.5" /></>,
  globe: <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></>,
  plusBox: <><rect x="4" y="4" width="16" height="16" rx="4" /><path d="M12 8.5v7M8.5 12h7" /></>,
  menu: <path d="M4 8h16M4 16h16" />,
  logout: <path d="M10 4H5v16h5M15 16l4-4-4-4M9 12h10" />,
  dots: <><circle cx="5" cy="12" r="1.2" fill="currentColor" /><circle cx="12" cy="12" r="1.2" fill="currentColor" /><circle cx="19" cy="12" r="1.2" fill="currentColor" /></>,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  list: <path d="M9 7h11M9 12h11M9 17h11M4.5 7h.01M4.5 12h.01M4.5 17h.01" />,
  fingerprint: <path d="M8 4.8A8 8 0 0 1 20 11.5M4 9a8 8 0 0 1 1.5-2.6M12 12v3a7 7 0 0 1-1.5 4.3M8.5 11.5a3.5 3.5 0 0 1 7 0v2.5a10 10 0 0 1-.8 4M16.2 20.5c.5-1.6.8-3.3.8-5v-4a5 5 0 0 0-7.5-4.3M5 12.5v1a10 10 0 0 1-1 4.5" />,
  sun: <><circle cx="12" cy="12" r="3.5" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4" /></>,
  chevron: <path d="m6 9 6 6 6-6" />,
  send: <path d="M12 19V5M6 11l6-6 6 6" />,
  paperclip: <path d="m15.5 7-6.8 6.8a1.8 1.8 0 0 0 2.5 2.5l7-7a3.6 3.6 0 0 0-5-5l-7 7a5.4 5.4 0 0 0 7.6 7.6L20 12.6" />,
  panel: <><rect x="3.5" y="4.5" width="17" height="15" rx="3" /><path d="M14.5 4.5v15" /></>,
  calendar: <><rect x="3.5" y="5" width="17" height="15" rx="3" /><path d="M3.5 10h17M8 3v4M16 3v4" /></>,
  bot: <><rect x="4.5" y="8" width="15" height="11" rx="3" /><path d="M12 4v4M9.5 13h.01M14.5 13h.01M2.5 13v2M21.5 13v2" /></>,
  mail: <><rect x="3.5" y="5.5" width="17" height="13" rx="2.5" /><path d="m4 7.5 8 5.5 8-5.5" /></>,
  image: <><rect x="3.5" y="3.5" width="17" height="17" rx="3" /><circle cx="9" cy="9" r="1.8" /><path d="m20.5 15-5-5L4 20.5" /></>,
  clock: <><circle cx="12" cy="12" r="8" /><path d="M12 8v4l2.5 1.5" /></>,
}

export default function Icon({ name, size = 22 }: { name: keyof typeof paths | string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" {...P}>
      {paths[name]}
    </svg>
  )
}
