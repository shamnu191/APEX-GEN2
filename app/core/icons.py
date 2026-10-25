from __future__ import annotations

from markupsafe import Markup, escape

# Small first-party SVG set: one stroke language, currentColor, no runtime dependency.
_PATHS = {
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    "analytics": '<path d="M4 20V12M10 20V8M16 20V14M22 20V4"/><path d="M2 22h20"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2m10 10 2 2M19 5l-2 2M7 17l-2 2"/>',
    "home": '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10.5V20h13v-9.5"/><path d="M9 20v-6h6v6"/>',
    "tasks": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="m8 9 2 2 4-4M8 16h8"/>',
    "bell": '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    "audit": '<path d="M12 8v5l3 2"/><circle cx="12" cy="12" r="9"/><path d="M3 12H1m22 0h-2"/>',
    "package": '<path d="m12 2 9 5v10l-9 5-9-5V7l9-5Z"/><path d="m3 7 9 5 9-5M12 12v10M7.5 4.5l9 5v4"/>',
    "building": '<path d="M4 21V3h12v18M16 9h4v12M8 7h4M8 11h4M8 15h4M8 19h4"/>',
    "tag": '<path d="M20 13 11 22l-9-9V4h9l9 9Z"/><circle cx="7" cy="9" r="1"/>',
    "warehouse": '<path d="m3 10 9-6 9 6v11H3V10Z"/><path d="M7 21v-7h10v7M7 10h10"/>',
    "pin": '<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>',
    "inventory": '<path d="M4 7h16v14H4zM7 3h10l2 4H5l2-4Z"/><path d="M9 12h6"/>',
    "movement": '<path d="M4 7h13m0 0-3-3m3 3-3 3M20 17H7m0 0 3 3m-3-3 3-3"/>',
    "box-plus": '<path d="m3 7 9 5 9-5-9-5-9 5Z"/><path d="m3 7 9 5v10M21 7l-9 5v10M12 12v10M17 15h5M19.5 12.5v5"/>',
    "allocation": '<path d="M4 4h7v7H4zM13 13h7v7h-7zM13 4h7v5h-7zM4 15h7v5H4z"/><path d="M11 7h2M7.5 11v4M16.5 9v4"/>',
    "receiving": '<path d="M3 21h18M5 21V9l7-5 7 5v12M9 14h6v7"/><path d="M12 8v5m-2-2 2 2 2-2"/>',
    "delivery": '<path d="M3 6h11v11H3zM14 10h4l3 3v4h-7z"/><circle cx="7" cy="18" r="2"/><circle cx="18" cy="18" r="2"/><path d="M6 10h5"/>',
    "warning": '<path d="M12 3 2 21h20L12 3Z"/><path d="M12 9v5M12 18h.01"/>',
    "shortage": '<path d="M4 5h16v14H4zM8 9h8M8 13h5"/><path d="M17 14v5m-2-2 2 2 2-2"/>',
    "transfer-out": '<path d="M4 5h9v14H4zM10 12h11m0 0-4-4m4 4-4 4"/>',
    "return": '<path d="M20 6h-9a7 7 0 0 0-7 7v5M4 18l-3-3m3 3 3-3"/><path d="M14 10h6v9h-8v-4"/>',
    "cube": '<path d="m12 2 9 5v10l-9 5-9-5V7l9-5Z"/><path d="m3 7 9 5 9-5M12 12v10"/>',
    "expand": '<path d="M8 3H3v5M16 3h5v5M3 16v5h5M21 16v5h-5"/><path d="M3 8l5-5M21 8l-5-5M3 16l5 5M21 16l-5 5"/>',
    "procurement": '<path d="M3 4h2l2 11h10l2-7H7M9 20h.01M17 20h.01"/><path d="M10 6h6M13 3v6"/>',
    "order-request": '<path d="M6 3h12v18H6zM9 7h6M9 11h6M9 15h3"/>',
    "file-plus": '<path d="M6 2h8l4 4v16H6zM14 2v5h5M9 14h6M12 11v6"/>',
    "clock-file": '<path d="M6 2h8l4 4v6M14 2v5h5"/><circle cx="15" cy="17" r="5"/><path d="M15 14v3l2 1"/>',
    "open-file": '<path d="M4 6h6l2 2h8l-2 12H4z"/>',
    "purchase-order": '<path d="M6 2h12v20H6zM9 7h6M9 11h6M9 15h6"/>',
    "shipment": '<path d="M3 17h18M5 17V9h9v8M14 12h4l3 3v2"/><circle cx="8" cy="19" r="2"/><circle cx="18" cy="19" r="2"/><path d="M8 6h8M12 3v6"/>',
    "workflow": '<circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="12" cy="18" r="2"/><path d="M7 6h10M6 8l5 8M18 8l-5 8"/>',
    "tracking": '<circle cx="6" cy="17" r="2"/><circle cx="18" cy="7" r="2"/><path d="M8 17c6 0 4-10 8-10M6 4v6M3 7h6"/>',
    "booked": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M8 3v4M16 3v4M3 10h18m-13 5 2 2 4-4"/>',
    "reports": '<path d="M5 3h14v18H5zM9 17v-4M12 17V9M15 17v-6"/>',
    "invoice": '<path d="M6 2h12v20H6zM9 7h6M9 11h6M9 15h3"/><path d="M15 15h3M15 18h3"/>',
    "bulk": '<path d="M4 4h16v16H4zM4 9h16M4 14h16M9 4v16M14 4v16"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 22a8 8 0 0 1 16 0"/>',
    "section": '<path d="M4 6h16M4 12h16M4 18h16"/>',
}


def render_icon(name: str | None, css_class: str = "apex-icon-svg") -> Markup:
    key = str(name or "section")
    body = _PATHS.get(key, _PATHS["section"])
    cls = escape(css_class)
    return Markup(f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
