"""Smart-shirt order: options, prices and checks. The server always recomputes
the price, so a changed page can't send a wrong total."""
from __future__ import annotations

import re

CURRENCY = "MAD"

COLORS = {
    "#1f2430": "Graphite", "#f2efe9": "Chalk", "#b23a48": "Redwood", "#69212d": "Wine",
    "#1f4e79": "Navy", "#2f6b4f": "Forest", "#2db6a3": "Teal", "#d9762b": "Sunset",
}
ACCENTS = {"#b23a48": "Redwood", "#f2efe9": "Chalk", "#1f2430": "Graphite", "#2db6a3": "Teal",
           "#e8c547": "Lemon", "#d77a7d": "Coral"}
SIZES = ["XS", "S", "M", "L", "XL", "XXL"]
FITS = {"compression": "Compression", "regular": "Regular", "loose": "Loose"}
SLEEVES = {"sleeveless": "Sleeveless", "short": "Short", "long": "Long"}
COLLARS = {"crew": "Round", "v": "V-neck"}
PACKS = {
    "essential": {"label": "Essential", "price": 0,
                  "sensors": ["ECG chest electrodes", "Heart rate and rhythm", "Bluetooth controller", "1000 mAh battery, USB-C"]},
    "sport": {"label": "Sport", "price": 190, "sensors": ["Everything in Essential", "Motion and cadence", "Skin temperature"]},
    "pro": {"label": "Pro", "price": 390, "sensors": ["Everything in Sport", "Humidity and sweat", "Status light"]},
}
PRICE = {"base": 590, "long": 40, "name": 30, "number": 20, "edge_ai": 450, "shipping": 30, "free_shipping_from": 1000}
EDGE_AI = {
    "label": "On-shirt AI",
    "price": PRICE["edge_ai"],
    "parts": ["STM32N6 microcontroller with neural processor",
              "Runs the heart-rhythm model on the shirt (no data sent to the cloud)",
              "Larger 1500 mAh battery for the extra processing"],
}
MAX_QTY = 5
DEFAULT_DESIGN = {"color": "#1f2430", "accent": "#b23a48", "size": "M", "fit": "compression", "sleeves": "short",
                  "collar": "crew", "pack": "sport", "name": "", "number": None, "logo": True, "edge_ai": False}
STATUS = {"received": "Received", "confirmed": "Confirmed by PulseGuard", "making": "Being made",
          "shipped": "Shipped", "delivered": "Delivered", "cancelled": "Cancelled"}

_HEX = re.compile(r"^#[0-9a-f]{6}$")
_PHONE = re.compile(r"^\+?[0-9 ()-]{8,20}$")


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("1", "true", "on", "yes")


def normalize_design(d: dict | None) -> dict:
    """Cleans a design: unknown values fall back to the default."""
    d = d or {}
    color = str(d.get("color") or "").lower()
    accent = str(d.get("accent") or "").lower()
    name = re.sub(r"[^A-Z0-9 .'-]", "", " ".join(str(d.get("name") or "").upper().split()))[:12]
    try:
        number = int(d.get("number")) if str(d.get("number") or "").strip() != "" else None
    except ValueError:
        number = None
    return {
        "color": color if _HEX.match(color) else DEFAULT_DESIGN["color"],
        "accent": accent if _HEX.match(accent) else DEFAULT_DESIGN["accent"],
        "size": d.get("size") if d.get("size") in SIZES else DEFAULT_DESIGN["size"],
        "fit": d.get("fit") if d.get("fit") in FITS else DEFAULT_DESIGN["fit"],
        "sleeves": d.get("sleeves") if d.get("sleeves") in SLEEVES else DEFAULT_DESIGN["sleeves"],
        "collar": d.get("collar") if d.get("collar") in COLLARS else DEFAULT_DESIGN["collar"],
        "pack": d.get("pack") if d.get("pack") in PACKS else DEFAULT_DESIGN["pack"],
        "name": name.strip(),
        "number": number if number is not None and 0 <= number <= 99 else None,
        "logo": d.get("logo", True) is not False and str(d.get("logo", "true")).lower() not in ("0", "false", "off"),
        "edge_ai": _truthy(d.get("edge_ai", False)),
    }


def unit_price(d: dict) -> int:
    return (PRICE["base"] + PACKS[d["pack"]]["price"] + (PRICE["long"] if d["sleeves"] == "long" else 0)
            + (PRICE["name"] if d["name"] else 0) + (PRICE["number"] if d["number"] is not None else 0)
            + (PRICE["edge_ai"] if d["edge_ai"] else 0))


def quote(design: dict | None, quantity=1) -> dict:
    d = normalize_design(design)
    try:
        qty = min(MAX_QTY, max(1, round(float(quantity))))
    except (TypeError, ValueError):
        qty = 1
    unit = unit_price(d)
    subtotal = unit * qty
    shipping = 0 if subtotal >= PRICE["free_shipping_from"] else PRICE["shipping"]
    return {"design": d, "quantity": qty, "unit": unit, "subtotal": subtotal, "shipping": shipping,
            "total": subtotal + shipping}


def check_shipping(s: dict | None) -> tuple[bool, dict, dict]:
    """Checks the delivery form. Returns (ok, errors by field, cleaned values)."""
    s = s or {}
    v = {k: str(s.get(k) or "").strip() for k in ("full_name", "phone", "address", "city", "postal_code")}
    errors = {}
    if not 2 <= len(v["full_name"]) <= 60:
        errors["full_name"] = "Enter your full name."
    if not _PHONE.match(v["phone"]) or len(re.sub(r"\D", "", v["phone"])) < 8:
        errors["phone"] = "Enter a phone number we can call, for example +212 6 12 34 56 78."
    if not 5 <= len(v["address"]) <= 120:
        errors["address"] = "Enter the street address."
    if not 2 <= len(v["city"]) <= 40:
        errors["city"] = "Enter the city."
    if v["postal_code"] and not re.match(r"^[0-9A-Za-z -]{3,10}$", v["postal_code"]):
        errors["postal_code"] = "Check the postal code."
    return not errors, errors, v


def money(n: int) -> str:
    return f"{n:,} {CURRENCY}"


def describe(d: dict) -> str:
    bits = [f"{PACKS[d['pack']]['label']} pack", COLORS.get(d["color"], d["color"]), d["size"], FITS[d["fit"]],
            f"{SLEEVES[d['sleeves']].lower()} sleeves", "V-neck" if d["collar"] == "v" else "round neck"]
    if d["edge_ai"]:
        bits.insert(1, "on-shirt AI")
    printed = " ".join(str(x) for x in (d["name"], d["number"]) if x not in ("", None))
    if printed:
        bits.append(f'print "{printed}"')
    return " · ".join(bits)


def shirt_svg(d: dict, view: str = "front") -> str:
    """A drawing of the shirt, generated in Python (front or back view)."""
    d = normalize_design(d)
    body, accent = d["color"], d["accent"]
    ink = "#1f2430" if body in ("#f2efe9",) else "#ffffff"
    sleeve = {"sleeveless": "", "short": "M60 70 L20 120 L45 140 L75 110 Z M240 70 L280 120 L255 140 L225 110 Z",
              "long": "M60 70 L15 230 L42 238 L78 115 Z M240 70 L285 230 L258 238 L222 115 Z"}[d["sleeves"]]
    width = {"compression": 0, "regular": 8, "loose": 16}[d["fit"]]
    neck = "M120 52 L150 95 L180 52" if d["collar"] == "v" and view == "front" else "M120 52 Q150 78 180 52"
    torso = f"M{120} 50 L{60 - width} 72 L{75 - width} 280 L{225 + width} 280 L{240 + width} 72 L180 50 Q150 70 120 50 Z"
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300" role="img" aria-label="Shirt preview">',
             f'<path d="{sleeve}" fill="{body}" stroke="{accent}" stroke-width="3"/>' if sleeve else "",
             f'<path d="{torso}" fill="{body}" stroke="{accent}" stroke-width="3"/>',
             f'<path d="{neck}" fill="none" stroke="{accent}" stroke-width="6" stroke-linecap="round"/>']
    if view == "front":
        if d["logo"]:
            parts.append(f'<path d="M163 120 l6 -8 l5 14 l5 -18 l5 12 h10" fill="none" stroke="{accent}" stroke-width="3"/>')
        if d["edge_ai"]:
            parts.append(f'<rect x="135" y="230" width="30" height="20" rx="4" fill="{accent}"/>'
                         f'<text x="150" y="244" font-size="9" text-anchor="middle" fill="{ink}" font-family="sans-serif">AI</text>')
    else:
        if d["name"]:
            parts.append(f'<text x="150" y="130" font-size="22" font-weight="700" text-anchor="middle" fill="{ink}" '
                         f'font-family="sans-serif">{d["name"]}</text>')
        if d["number"] is not None:
            parts.append(f'<text x="150" y="210" font-size="64" font-weight="800" text-anchor="middle" fill="{accent}" '
                         f'font-family="sans-serif">{d["number"]}</text>')
    parts.append("</svg>")
    return "".join(parts)
