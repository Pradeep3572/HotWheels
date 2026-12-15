"""Generate sleek collector die-cast SVG artwork for Hot Wheels cars."""

import html
import os

COLOR_PALETTE = {
    "laguna seca blue": ("#0ea5e9", "#0369a1"),
    "alpine white": ("#f8fafc", "#cbd5e1"),
    "chamonix white": ("#f1f5f9", "#94a3b8"),
    "signal yellow": ("#facc15", "#ca8a04"),
    "bayside blue": ("#2563eb", "#1d4ed8"),
    "championship white": ("#ffffff", "#d1d5db"),
    "gloss black": ("#334155", "#0f172a"),
    "blue ember": ("#4f46e5", "#312e81"),
    "verde mantis": ("#4ade80", "#15803d"),
    "papaya orange": ("#fb923c", "#c2410c"),
    "spectraflame red": ("#ef4444", "#991b1b"),
    "solar octane": ("#f97316", "#9a3412"),
    "flame red": ("#ef4444", "#b91c1c"),
}


def _resolve_colors(color_name: str) -> tuple[str, str]:
    key = (color_name or "").strip().lower()
    for name, pair in COLOR_PALETTE.items():
        if name in key:
            return pair
    if "blue" in key:
        return ("#3b82f6", "#1e40af")
    if "red" in key:
        return ("#ef4444", "#991b1b")
    if "yellow" in key or "gold" in key:
        return ("#facc15", "#b45309")
    if "green" in key:
        return ("#22c55e", "#166534")
    if "orange" in key:
        return ("#fb923c", "#c2410c")
    if "white" in key or "silver" in key:
        return ("#e2e8f0", "#64748b")
    if "black" in key:
        return ("#475569", "#0f172a")
    return ("#f97316", "#dc2626")


def _car_body_path(category: str) -> str:
    cat = (category or "").lower()
    if "truck" in cat or "suv" in cat:
        return (
            "M62,146 L74,112 L138,108 L168,84 L245,84 L268,112 L334,116 "
            "L344,146 Z"
        )
    if "porsche" in cat or "exotic" in cat:
        return (
            "M56,148 L72,126 L128,114 L178,88 L244,90 L294,116 L342,124 "
            "L346,148 Z"
        )
    if "muscle" in cat:
        return (
            "M54,148 L64,120 L144,114 L174,88 L252,88 L286,114 L344,120 "
            "L346,148 Z"
        )
    if "track" in cat:
        return (
            "M48,148 L78,122 L136,118 L184,96 L246,98 L302,118 L348,128 "
            "L344,148 Z"
        )
    # Default coupe / BMW / JDM silhouette
    return (
        "M58,148 L68,122 L132,112 L174,86 L252,86 L292,114 L342,124 "
        "L344,148 Z"
    )


def render_car_svg(car_name: str, category: str, color: str, condition: str = "Sealed") -> str:
    """Render an inline SVG card art for a Hot Wheels car."""
    c1, c2 = _resolve_colors(color)
    body = _car_body_path(category)
    safe_name = html.escape((car_name or "Hot Wheels")[:28])
    safe_cat = html.escape((category or "Diecast").upper()[:16])
    safe_cond = html.escape((condition or "Sealed").upper())

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 220" width="400" height="220">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="55%" stop-color="#1e293b"/>
      <stop offset="100%" stop-color="#090d16"/>
    </linearGradient>
    <linearGradient id="carPaint" x1="0" y1="0" x2="1" y2="0.8">
      <stop offset="0%" stop-color="{c1}"/>
      <stop offset="100%" stop-color="{c2}"/>
    </linearGradient>
    <linearGradient id="flame" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#ff6b00"/>
      <stop offset="100%" stop-color="#facc15"/>
    </linearGradient>
  </defs>
  <rect width="400" height="220" rx="14" fill="url(#bg)"/>
  <path d="M0,185 Q130,145 270,175 T400,158 L400,220 L0,220 Z" fill="#ff5500" opacity="0.14"/>
  <path d="M18,34 L120,34 L106,52 L18,52 Z" fill="url(#flame)" opacity="0.92"/>
  <text x="26" y="47" font-family="Arial, sans-serif" font-size="11" font-weight="800" fill="#0f172a">{safe_cat}</text>
  <rect x="292" y="26" width="90" height="22" rx="11" fill="#1e293b" stroke="#475569" stroke-width="1"/>
  <text x="337" y="41" text-anchor="middle" font-family="Arial, sans-serif" font-size="10" font-weight="700" fill="#f8fafc">{safe_cond}</text>
  <ellipse cx="200" cy="158" rx="142" ry="12" fill="#020617" opacity="0.75"/>
  <path d="{body}" fill="url(#carPaint)" stroke="#f8fafc" stroke-opacity="0.35" stroke-width="1.5"/>
  <path d="M142,112 L176,92 L242,92 L272,112 Z" fill="#0f172a" opacity="0.85"/>
  <line x1="210" y1="92" x2="212" y2="112" stroke="#64748b" stroke-width="2"/>
  <path d="M90,132 L310,132" stroke="#ffffff" stroke-opacity="0.25" stroke-width="2"/>
  <circle cx="114" cy="148" r="21" fill="#090d16" stroke="#94a3b8" stroke-width="3"/>
  <circle cx="114" cy="148" r="10" fill="#cbd5e1"/>
  <circle cx="114" cy="148" r="4" fill="#0f172a"/>
  <circle cx="286" cy="148" r="21" fill="#090d16" stroke="#94a3b8" stroke-width="3"/>
  <circle cx="286" cy="148" r="10" fill="#cbd5e1"/>
  <circle cx="286" cy="148" r="4" fill="#0f172a"/>
  <text x="24" y="198" font-family="Arial, sans-serif" font-size="14" font-weight="700" fill="#f8fafc">{safe_name}</text>
  <text x="376" y="198" text-anchor="end" font-family="Arial, sans-serif" font-size="11" font-weight="700" fill="#f97316">1:64 DIECAST</text>
</svg>"""


def ensure_seed_car_svgs(base_dir: str) -> None:
    """Create static SVG files for seeded Hot Wheels cars if missing."""
    cars_dir = os.path.join(base_dir, "static", "images", "cars")
    os.makedirs(cars_dir, exist_ok=True)
    specs = [
        ("bmw_m3_e46.svg", "BMW M3 E46 GTR", "BMW", "Laguna Seca Blue", "Sealed"),
        ("bmw_m4_gt3.svg", "BMW M4 GT3", "BMW", "Alpine White", "Open Piece"),
        ("bmw_2002.svg", "BMW 2002 Turbo", "BMW", "Chamonix White", "Sealed"),
        ("porsche_gt3rs.svg", "Porsche 911 GT3 RS", "Porsche", "Signal Yellow", "Sealed"),
        ("nissan_r34.svg", "Nissan Skyline GT-R R34", "JDM", "Bayside Blue", "Sealed"),
        ("honda_ek9.svg", "Honda Civic Type R EK9", "JDM", "Championship White", "Open Piece"),
        ("dodge_charger.svg", "1969 Dodge Charger R/T", "Muscle", "Gloss Black", "Sealed"),
        ("mustang_dark.svg", "Ford Mustang Dark Horse", "Muscle", "Blue Ember", "Open Piece"),
        ("lambo_sterrato.svg", "Lamborghini Sterrato", "Exotics", "Verde Mantis", "Sealed"),
        ("mclaren_f1.svg", "McLaren F1 GTR", "Exotics", "Papaya Orange", "Sealed"),
        ("twin_mill.svg", "Twin Mill III", "Track", "Spectraflame Red", "Open Piece"),
        ("toyota_tacoma.svg", "Toyota Tacoma TRD Pro", "Trucks & SUVs", "Solar Octane", "Sealed"),
    ]
    for filename, name, cat, color, cond in specs:
        target = os.path.join(cars_dir, filename)
        if not os.path.exists(target):
            with open(target, "w", encoding="utf-8") as f:
                f.write(render_car_svg(name, cat, color, cond))
