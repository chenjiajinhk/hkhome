"""Geocode the 12 selected HOS/GSH courts and build a mobile-friendly Leaflet map page.

Modes:
  --geocode-only  Query Nominatim for WGS84 coords and save data/court_coords.json
  --build-only    Generate index.html from data/28hse_listings.json + data/court_coords.json
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT_DIR = Path(__file__).resolve().parent.parent
LISTINGS_JSON = ROOT_DIR / "data" / "28hse_listings.json"
COORDS_JSON = ROOT_DIR / "data" / "court_coords.json"
OUTPUT_HTML = ROOT_DIR / "index.html"

TARGET_COURTS = [
    "青俊苑",
    "尚文苑",
    "尚翠苑",
    "美盈苑",
    "美柏苑",
    "嘉順苑",
    "彩禾苑",
    "景泰苑",
    "麗翠苑",
    "彩興苑",
    "凱樂苑",
    "冠德苑",
]

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
HEADERS = {"User-Agent": "hkhome-hos-map/1.0 (https://github.com/chenjiajinhk)"}


def in_hk_bounds(lat: float, lon: float) -> bool:
    return 22.15 <= lat <= 22.56 and 113.82 <= lon <= 114.45


def nominatim_search(query: str) -> dict[str, Any] | None:
    params = urlencode({"q": query, "format": "json", "limit": "3", "accept-language": "zh-HK,en"})
    req = Request(f"{NOMINATIM_URL}?{params}", headers=HEADERS)
    with urlopen(req, timeout=20) as resp:
        items = json.loads(resp.read().decode("utf-8"))
    for it in items:
        lat = float(it["lat"])
        lon = float(it["lon"])
        if in_hk_bounds(lat, lon):
            return {
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "display_name": it.get("display_name", ""),
                "osm_type": it.get("osm_type", ""),
                "osm_id": it.get("osm_id", ""),
                "query_used": query,
            }
    return None


def geocode_all() -> None:
    data = json.loads(LISTINGS_JSON.read_text(encoding="utf-8"))
    court_map = {e["court"]["tc_name"]: e["court"] for e in data["courts"]}

    coords: dict[str, Any] = {}
    for idx, name in enumerate(TARGET_COURTS, start=1):
        c = court_map[name]
        hit = nominatim_search(f"{name} Hong Kong")
        if hit is None and c.get("en_name"):
            time.sleep(1.1)
            hit = nominatim_search(f"{c['en_name']} Hong Kong")
        if hit is None:
            raise RuntimeError(f"Failed to geocode {name} ({c.get('en_name')})")
        coords[name] = hit
        print(f"[{idx}/{len(TARGET_COURTS)}] {name}: ({hit['lat']}, {hit['lon']}) -> {hit['display_name'][:70]}")
        if idx < len(TARGET_COURTS):
            time.sleep(1.1)

    COORDS_JSON.write_text(json.dumps(coords, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(coords)} coordinates -> {COORDS_JSON}")


def fmt_price_wan(val: float) -> str:
    return f"{int(val)}" if float(val).is_integer() else f"{val:g}"


def build_map_html() -> None:
    data = json.loads(LISTINGS_JSON.read_text(encoding="utf-8"))
    coords = json.loads(COORDS_JSON.read_text(encoding="utf-8"))

    by_name = {e["court"]["tc_name"]: e for e in data["courts"]}
    map_courts: list[dict[str, Any]] = []

    for name in TARGET_COURTS:
        entry = by_name[name]
        c = entry["court"]
        coord = coords[name]
        listings = entry["listings"]
        prices = [x["price_wan"] for x in listings if x.get("price_wan") is not None]
        areas = [x["saleable_sqft"] for x in listings if x.get("saleable_sqft") is not None]

        min_p = min(prices) if prices else None
        max_p = max(prices) if prices else None
        if min_p is not None and max_p is not None:
            price_range_str = (
                f"{fmt_price_wan(min_p)}萬"
                if min_p == max_p
                else f"{fmt_price_wan(min_p)}–{fmt_price_wan(max_p)}萬"
            )
        else:
            price_range_str = "暫無放盤"

        map_courts.append(
            {
                "name": c["tc_name"],
                "en_name": c["en_name"],
                "scheme": c["scheme"],
                "scheme_label": "綠置居" if c["scheme"] == "GSH" else "居屋",
                "region": c["tc_region"],
                "district": c["tc_district"],
                "sub_district": c["tc_sub_district"],
                "date_of_intake": c["date_of_intake"],
                "age_years": c["age_years"],
                "blocks": c["blocks"],
                "flats": c["flats"],
                "saleable_sqft_min": c["saleable_sqft_min"],
                "saleable_sqft_max": c["saleable_sqft_max"],
                "discount_raw": c.get("discount_raw", ""),
                "detail_url": c.get("detail_url", ""),
                "floorplan_url": c.get("floorplan_url", ""),
                "estate_intro": entry.get("estate_intro", ""),
                "estate_28hse_url": entry.get("estate_28hse_url", ""),
                "lat": coord["lat"],
                "lon": coord["lon"],
                "listing_count": len(listings),
                "min_price_wan": min_p,
                "max_price_wan": max_p,
                "price_range_str": price_range_str,
                "min_area": min(areas) if areas else None,
                "max_area": max(areas) if areas else None,
                "listings": listings,
            }
        )

    # Sort quick-select strip by min_price_wan ascending
    map_courts.sort(key=lambda x: (x["min_price_wan"] if x["min_price_wan"] is not None else 99999, x["name"]))
    total_listings = sum(c["listing_count"] for c in map_courts)
    embedded_json = json.dumps(
        {"generated_at": data["generated_at"], "courts": map_courts},
        ensure_ascii=False,
    ).replace("</", "<\\/")

    html_doc = f"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, viewport-fit=cover">
<title>綠表居二放盤地圖（12 屋苑 · >420 呎未補地價）</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css" crossorigin="">
<style>
  :root {{
    --hos: #145374;
    --gsh: #1b7a43;
    --accent: #b42318;
    --bg: #ffffff;
    --surface: #f6f8fb;
    --text: #182230;
    --muted: #5b6778;
    --border: #dce3ec;
    --safe-b: env(safe-area-inset-bottom, 0px);
    --safe-t: env(safe-area-inset-top, 0px);
  }}
  * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
  html, body {{
    margin: 0;
    padding: 0;
    height: 100%;
    height: 100dvh;
    width: 100%;
    overflow: hidden;
    font-family: "PingFang HK", "Microsoft JhengHei", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif;
    color: var(--text);
    background: #e9eef5;
  }}
  #map {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    z-index: 1;
  }}
  /* Top Floating Bar */
  .top-bar {{
    position: fixed;
    top: calc(10px + var(--safe-t));
    left: 10px;
    right: 10px;
    z-index: 600;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    background: rgba(255, 255, 255, 0.95);
    backdrop-filter: blur(8px);
    border: 1px solid rgba(20, 83, 116, 0.16);
    border-radius: 12px;
    padding: 8px 12px;
    box-shadow: 0 4px 16px rgba(15, 23, 42, 0.12);
    max-width: 780px;
  }}
  .top-title-wrap {{
    min-width: 0;
  }}
  .top-title {{
    font-size: 16px;
    font-weight: 800;
    color: #0e3d56;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .top-sub {{
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .top-actions {{
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }}
  .top-btn {{
    border: 1px solid #cbd6e2;
    background: #fff;
    color: #0e3d56;
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
    font-weight: 700;
    text-decoration: none;
    cursor: pointer;
    font-family: inherit;
    white-space: nowrap;
  }}
  .top-btn:active {{ background: #e8f1f8; }}
  .top-btn-primary {{
    background: var(--hos);
    color: #fff;
    border-color: var(--hos);
  }}
  /* Leaflet Layer Control Position below Top Bar */
  .leaflet-top.leaflet-right {{
    top: calc(68px + var(--safe-t));
    right: 6px;
  }}
  .leaflet-top.leaflet-left {{
    top: calc(68px + var(--safe-t));
  }}
  /* Custom Court Marker Pill */
  .court-marker-wrap {{
    background: transparent;
    border: none;
  }}
  .court-pin {{
    display: inline-flex;
    flex-direction: column;
    align-items: center;
    background: #ffffff;
    border: 2px solid var(--hos);
    border-radius: 10px;
    padding: 3px 8px;
    box-shadow: 0 3px 10px rgba(15, 23, 42, 0.28);
    white-space: nowrap;
    transform: translate(-50%, -100%);
    transition: transform 0.15s ease, box-shadow 0.15s ease;
    cursor: pointer;
  }}
  .court-pin.is-gsh {{
    border-color: var(--gsh);
  }}
  .court-pin.is-active {{
    background: #0e3d56;
    color: #fff;
    transform: translate(-50%, -108%) scale(1.08);
    box-shadow: 0 6px 18px rgba(14, 61, 86, 0.42);
    z-index: 999;
  }}
  .court-pin.is-gsh.is-active {{
    background: var(--gsh);
  }}
  .court-pin::after {{
    content: "";
    position: absolute;
    bottom: -7px;
    left: 50%;
    transform: translateX(-50%);
    border-width: 7px 6px 0 6px;
    border-style: solid;
    border-color: var(--hos) transparent transparent transparent;
  }}
  .court-pin.is-gsh::after {{
    border-top-color: var(--gsh);
  }}
  .court-pin.is-active::after {{
    border-top-color: #0e3d56;
  }}
  .court-pin.is-gsh.is-active::after {{
    border-top-color: var(--gsh);
  }}
  .pin-name {{
    font-size: 13px;
    font-weight: 800;
    line-height: 1.25;
    display: flex;
    align-items: center;
    gap: 4px;
  }}
  .pin-dot {{
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--hos);
    display: inline-block;
  }}
  .is-gsh .pin-dot {{ background: var(--gsh); }}
  .is-active .pin-dot {{ background: #ffd166; }}
  .pin-price {{
    font-size: 11px;
    font-weight: 700;
    color: var(--accent);
    line-height: 1.2;
  }}
  .is-active .pin-price {{
    color: #ffefc2;
  }}
  /* Bottom Quick-Select Strip */
  .quick-strip {{
    position: fixed;
    left: 0;
    right: 0;
    bottom: calc(10px + var(--safe-b));
    z-index: 600;
    display: flex;
    gap: 8px;
    overflow-x: auto;
    padding: 4px 12px;
    scrollbar-width: none;
    -webkit-overflow-scrolling: touch;
  }}
  .quick-strip::-webkit-scrollbar {{ display: none; }}
  .strip-chip {{
    flex: 0 0 auto;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    background: rgba(255, 255, 255, 0.96);
    border: 1.5px solid #cbd6e2;
    border-radius: 10px;
    padding: 6px 11px;
    box-shadow: 0 3px 10px rgba(15, 23, 42, 0.14);
    cursor: pointer;
    font-family: inherit;
    text-align: left;
  }}
  .strip-chip.is-active {{
    background: #0e3d56;
    border-color: #0e3d56;
    color: #fff;
  }}
  .chip-top {{
    font-size: 14px;
    font-weight: 800;
    display: flex;
    align-items: center;
    gap: 5px;
  }}
  .chip-badge {{
    font-size: 10px;
    padding: 1px 5px;
    border-radius: 4px;
    background: #e7f1f8;
    color: var(--hos);
    font-weight: 700;
  }}
  .chip-badge.gsh {{
    background: #e8f5ee;
    color: var(--gsh);
  }}
  .strip-chip.is-active .chip-badge {{
    background: rgba(255,255,255,0.22);
    color: #fff;
  }}
  .chip-sub {{
    font-size: 12px;
    color: var(--accent);
    font-weight: 700;
    margin-top: 2px;
  }}
  .strip-chip.is-active .chip-sub {{
    color: #ffefc2;
  }}
  /* Backdrop & Bottom Sheet / Desktop Drawer */
  .sheet-backdrop {{
    position: fixed;
    inset: 0;
    background: rgba(15, 23, 42, 0.36);
    z-index: 900;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s ease;
  }}
  .sheet-backdrop.open {{
    opacity: 1;
    pointer-events: auto;
  }}
  .drawer {{
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 1000;
    background: #fff;
    border-radius: 18px 18px 0 0;
    box-shadow: 0 -8px 30px rgba(15, 23, 42, 0.24);
    max-height: 78dvh;
    display: flex;
    flex-direction: column;
    transform: translateY(105%);
    transition: transform 0.25s cubic-bezier(0.22, 1, 0.36, 1);
    padding-bottom: var(--safe-b);
  }}
  .drawer.open {{
    transform: translateY(0);
  }}
  .drawer-handle {{
    width: 42px;
    height: 4px;
    background: #cbd5e1;
    border-radius: 999px;
    margin: 8px auto 2px;
    flex-shrink: 0;
  }}
  .drawer-head {{
    padding: 8px 16px 12px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }}
  .drawer-head-top {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 10px;
  }}
  .drawer-badges {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 4px;
  }}
  .d-badge {{
    font-size: 12px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 5px;
    background: #eef3f8;
    color: #334155;
  }}
  .d-badge.hos {{ background: #e7f1f8; color: var(--hos); }}
  .d-badge.gsh {{ background: #e8f5ee; color: var(--gsh); }}
  .drawer-title {{
    margin: 0;
    font-size: 21px;
    font-weight: 800;
    color: #0e3d56;
  }}
  .drawer-title span {{
    font-size: 14px;
    font-weight: 400;
    color: var(--muted);
    margin-left: 4px;
  }}
  .close-btn {{
    width: 36px;
    height: 36px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: #f8fafc;
    color: #334155;
    font-size: 18px;
    font-weight: 700;
    cursor: pointer;
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }}
  .drawer-stats {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px 14px;
    margin-top: 8px;
    font-size: 14px;
  }}
  .stat-strong {{ font-weight: 800; color: var(--accent); }}
  .drawer-ext {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 9px;
  }}
  .ext-link {{
    font-size: 12px;
    font-weight: 700;
    text-decoration: none;
    padding: 4px 10px;
    border-radius: 6px;
    border: 1px solid #cbd6e2;
    color: #0e3d56;
    background: #f8fafc;
  }}
  .ext-link.hse {{
    background: #fff5f7;
    border-color: #e6b8c4;
    color: #961e40;
  }}
  .drawer-body {{
    overflow-y: auto;
    padding: 12px 14px 20px;
    -webkit-overflow-scrolling: touch;
  }}
  .estate-intro {{
    font-size: 13px;
    color: #475569;
    background: #f8fafc;
    border-left: 3px solid #cbd5e1;
    padding: 6px 10px;
    margin: 0 0 12px;
    border-radius: 0 6px 6px 0;
  }}
  .listing-card {{
    display: block;
    text-decoration: none;
    color: inherit;
    background: #fff;
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 13px;
    margin-bottom: 10px;
    box-shadow: 0 1px 4px rgba(15, 23, 42, 0.05);
    transition: border-color 0.15s, background 0.15s;
  }}
  .listing-card:active {{
    background: #f0f6fc;
    border-color: var(--hos);
  }}
  .lc-top {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 4px;
  }}
  .lc-price {{
    font-size: 18px;
    font-weight: 800;
    color: var(--accent);
  }}
  .lc-unit-price {{
    font-size: 13px;
    color: var(--muted);
    font-weight: 600;
    margin-left: 4px;
  }}
  .lc-area {{
    font-size: 15px;
    font-weight: 800;
    color: #0e3d56;
    white-space: nowrap;
  }}
  .lc-title {{
    font-size: 15px;
    font-weight: 700;
    color: #0b5394;
    line-height: 1.4;
    margin-bottom: 6px;
  }}
  .lc-meta {{
    font-size: 13px;
    color: var(--muted);
    display: flex;
    flex-wrap: wrap;
    gap: 6px 12px;
    margin-bottom: 6px;
  }}
  .lc-tags {{
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
  }}
  .lc-tag {{
    font-size: 11px;
    padding: 2px 7px;
    border-radius: 4px;
    background: #eef2f6;
    color: #3b4656;
  }}
  .lc-tag.green {{
    background: #e8f5ee;
    color: var(--gsh);
    font-weight: 700;
  }}
  .lc-tag.pin {{
    background: #fff3cd;
    color: #856404;
    font-weight: 700;
  }}
  .lc-arrow {{
    font-size: 12px;
    color: #0b5394;
    font-weight: 700;
    margin-top: 6px;
    text-align: right;
  }}
  @media (min-width: 860px) {{
    .drawer {{
      top: 12px;
      bottom: 12px;
      right: 12px;
      left: auto;
      width: 430px;
      max-height: calc(100dvh - 24px);
      border-radius: 16px;
      transform: translateX(110%);
    }}
    .drawer.open {{
      transform: translateX(0);
    }}
    .drawer-handle {{ display: none; }}
    .quick-strip {{
      justify-content: center;
    }}
    .listing-card:hover {{
      border-color: var(--hos);
      background: #f8fbff;
    }}
  }}
</style>
</head>
<body>
<div id="map"></div>

<header class="top-bar">
  <div class="top-title-wrap">
    <div class="top-title">綠表居二放盤地圖（{len(map_courts)} 屋苑）</div>
    <div class="top-sub">實用 &gt; 420 呎 · 未補地價 · 共 {total_listings} 個近期放盤（點擊地標看連結）</div>
  </div>
  <div class="top-actions">
    <button type="button" class="top-btn top-btn-primary" id="btn-fit">全景</button>
    <a class="top-btn" href="./hos_listings.html">表格版</a>
  </div>
</header>

<div class="quick-strip" id="quick-strip"></div>

<div class="sheet-backdrop" id="backdrop"></div>
<aside class="drawer" id="drawer" aria-hidden="true">
  <div class="drawer-handle"></div>
  <div class="drawer-head" id="drawer-head"></div>
  <div class="drawer-body" id="drawer-body"></div>
</aside>

<script src="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js" crossorigin=""></script>
<script>
const MAP_DATA = {embedded_json};

(function() {{
  const map = L.map('map', {{
    center: [22.345, 114.175],
    zoom: 12,
    zoomControl: true
  }});

  // Hong Kong LandsD Geodata Basemap + Traditional Chinese Labels
  const hkBase = L.tileLayer(
    'https://mapapi.geodata.gov.hk/gs/api/v1.0.0/xyz/basemap/wgs84/{{z}}/{{x}}/{{y}}.png',
    {{ maxZoom: 19, attribution: '© 香港地政總署 LandsD' }}
  );
  const hkLabel = L.tileLayer(
    'https://mapapi.geodata.gov.hk/gs/api/v1.0.0/xyz/label/hk/tc/wgs84/{{z}}/{{x}}/{{y}}.png',
    {{ maxZoom: 19, pane: 'overlayPane' }}
  );
  const hkGroup = L.layerGroup([hkBase, hkLabel]).addTo(map);

  const osmLayer = L.tileLayer(
    'https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',
    {{ maxZoom: 19, attribution: '© OpenStreetMap' }}
  );

  L.control.layers(
    {{ '香港地政圖 (中文)': hkGroup, 'OpenStreetMap': osmLayer }},
    null,
    {{ position: 'topright' }}
  ).addTo(map);

  const stripEl = document.getElementById('quick-strip');
  const backdropEl = document.getElementById('backdrop');
  const drawerEl = document.getElementById('drawer');
  const drawerHeadEl = document.getElementById('drawer-head');
  const drawerBodyEl = document.getElementById('drawer-body');

  const markers = new Map();
  const chips = new Map();
  const boundsPoints = [];
  let activeName = null;

  function escHtml(s) {{
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }}

  function buildMarkerHtml(c, isActive) {{
    const gshCls = c.scheme === 'GSH' ? ' is-gsh' : '';
    const actCls = isActive ? ' is-active' : '';
    return (
      '<div class="court-pin' + gshCls + actCls + '">' +
        '<div class="pin-name"><span class="pin-dot"></span>' + escHtml(c.name) + '</div>' +
        '<div class="pin-price">' + escHtml(c.price_range_str) + ' · ' + c.listing_count + '盤</div>' +
      '</div>'
    );
  }}

  function makeIcon(c, isActive) {{
    return L.divIcon({{
      className: 'court-marker-wrap',
      html: buildMarkerHtml(c, isActive),
      iconSize: null,
      iconAnchor: [0, 0]
    }});
  }}

  function openCourt(name) {{
    const c = MAP_DATA.courts.find(x => x.name === name);
    if (!c) return;

    if (activeName && markers.has(activeName)) {{
      const prevC = MAP_DATA.courts.find(x => x.name === activeName);
      markers.get(activeName).setIcon(makeIcon(prevC, false));
      markers.get(activeName).setZIndexOffset(0);
      if (chips.has(activeName)) chips.get(activeName).classList.remove('is-active');
    }}

    activeName = name;
    const mk = markers.get(name);
    if (mk) {{
      mk.setIcon(makeIcon(c, true));
      mk.setZIndexOffset(1000);
    }}
    if (chips.has(name)) {{
      const chip = chips.get(name);
      chip.classList.add('is-active');
      chip.scrollIntoView({{ behavior: 'smooth', inline: 'center', block: 'nearest' }});
    }}

    // Pan so marker sits visibly in upper portion on mobile
    const targetZoom = Math.max(map.getZoom(), 14);
    const pt = map.project([c.lat, c.lon], targetZoom);
    const isMobile = window.innerWidth < 860;
    const offsetPt = isMobile ? L.point(pt.x, pt.y + 120) : L.point(pt.x + 140, pt.y);
    map.setView(map.unproject(offsetPt, targetZoom), targetZoom, {{ animate: true }});

    const schemeCls = c.scheme === 'GSH' ? 'gsh' : 'hos';
    const areaTxt = c.min_area ? (c.min_area + '–' + c.max_area + ' 呎') : (c.saleable_sqft_min + '–' + c.saleable_sqft_max + ' 呎');

    drawerHeadEl.innerHTML =
      '<div class="drawer-head-top">' +
        '<div>' +
          '<div class="drawer-badges">' +
            '<span class="d-badge ' + schemeCls + '">' + escHtml(c.scheme_label) + '</span>' +
            '<span class="d-badge">' + escHtml(c.region + ' · ' + c.district + '（' + c.sub_district + '）') + '</span>' +
            '<span class="d-badge">入伙 ' + escHtml(c.date_of_intake) + '（約' + c.age_years + '年）</span>' +
          '</div>' +
          '<h2 class="drawer-title">' + escHtml(c.name) + '<span>' + escHtml(c.en_name) + '</span></h2>' +
        '</div>' +
        '<button type="button" class="close-btn" id="drawer-close" aria-label="關閉">✕</button>' +
      '</div>' +
      '<div class="drawer-stats">' +
        '<div>叫價：<span class="stat-strong">' + escHtml(c.price_range_str) + '</span></div>' +
        '<div>放盤面積：<strong>' + escHtml(areaTxt) + '</strong></div>' +
        '<div>收錄：<strong>' + c.listing_count + ' 個放盤</strong></div>' +
      '</div>' +
      '<div class="drawer-ext">' +
        (c.estate_28hse_url ? '<a class="ext-link hse" href="' + escHtml(c.estate_28hse_url) + '" target="_blank" rel="noopener noreferrer">28Hse 屋苑專頁 ↗</a>' : '') +
        (c.floorplan_url ? '<a class="ext-link" href="' + escHtml(c.floorplan_url) + '" target="_blank" rel="noopener noreferrer">房委會圖則 ↗</a>' : '') +
        (c.detail_url ? '<a class="ext-link" href="' + escHtml(c.detail_url) + '" target="_blank" rel="noopener noreferrer">房委會資料 ↗</a>' : '') +
      '</div>';

    let bodyHtml = '';
    if (c.estate_intro) {{
      bodyHtml += '<p class="estate-intro">' + escHtml(c.estate_intro) + '</p>';
    }}
    c.listings.forEach((item, idx) => {{
      const priceDisp = item.price_text || (item.price_wan ? ('售 $' + item.price_wan + ' 萬') : '—');
      const unitP = item.unit_price ? ('@' + Number(item.unit_price).toLocaleString() + '/呎') : '';
      const areaDisp = item.saleable_sqft ? (item.saleable_sqft + ' 呎') : '—';
      const tagsHtml = (item.is_top ? '<span class="lc-tag pin">置頂</span>' : '') +
        (item.labels || [])
          .filter(lb => lb !== '居屋')
          .map(lb => '<span class="lc-tag' + (lb === '未補地價' ? ' green' : '') + '">' + escHtml(lb) + '</span>')
          .join('');

      bodyHtml +=
        '<a class="listing-card" href="' + escHtml(item.url) + '" target="_blank" rel="noopener noreferrer">' +
          '<div class="lc-top">' +
            '<div><span class="lc-price">' + escHtml(priceDisp) + '</span><span class="lc-unit-price">' + escHtml(unitP) + '</span></div>' +
            '<div class="lc-area">' + escHtml(areaDisp) + '</div>' +
          '</div>' +
          '<div class="lc-title">' + (idx + 1) + '. ' + escHtml(item.title) + '</div>' +
          '<div class="lc-meta">' +
            (item.unit_info ? '<span>' + escHtml(item.unit_info) + '</span>' : '') +
            (item.agency ? '<span>' + escHtml(item.agency) + '</span>' : '') +
            (item.posted_time ? '<span>' + escHtml(item.posted_time) + '</span>' : '') +
          '</div>' +
          '<div class="lc-tags">' + tagsHtml + '</div>' +
          '<div class="lc-arrow">點擊跳轉 28Hse 查看詳情 →</div>' +
        '</a>';
    }});

    drawerBodyEl.innerHTML = bodyHtml;
    drawerBodyEl.scrollTop = 0;
    document.getElementById('drawer-close').addEventListener('click', closeDrawer);
    backdropEl.classList.add('open');
    drawerEl.classList.add('open');
    drawerEl.setAttribute('aria-hidden', 'false');
  }}

  function closeDrawer() {{
    backdropEl.classList.remove('open');
    drawerEl.classList.remove('open');
    drawerEl.setAttribute('aria-hidden', 'true');
  }}

  MAP_DATA.courts.forEach(c => {{
    boundsPoints.push([c.lat, c.lon]);
    const mk = L.marker([c.lat, c.lon], {{ icon: makeIcon(c, false) }}).addTo(map);
    mk.on('click', () => openCourt(c.name));
    markers.set(c.name, mk);

    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'strip-chip';
    chip.innerHTML =
      '<div class="chip-top">' + escHtml(c.name) +
        '<span class="chip-badge ' + (c.scheme === 'GSH' ? 'gsh' : '') + '">' + c.listing_count + '盤</span>' +
      '</div>' +
      '<div class="chip-sub">' + escHtml(c.price_range_str) + '</div>';
    chip.addEventListener('click', () => openCourt(c.name));
    stripEl.appendChild(chip);
    chips.set(c.name, chip);
  }});

  function fitAll() {{
    if (boundsPoints.length) {{
      map.fitBounds(boundsPoints, {{ padding: [70, 50], maxZoom: 13 }});
    }}
  }}
  fitAll();

  document.getElementById('btn-fit').addEventListener('click', () => {{
    closeDrawer();
    fitAll();
  }});
  backdropEl.addEventListener('click', closeDrawer);
  document.addEventListener('keydown', e => {{
    if (e.key === 'Escape') closeDrawer();
  }});
}})();
</script>
</body>
</html>
"""
    OUTPUT_HTML.write_text(html_doc, encoding="utf-8")
    print(f"Generated {OUTPUT_HTML} ({len(html_doc):,} bytes, {len(map_courts)} courts, {total_listings} listings)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Geocode 12 courts & build mobile interactive map page.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--geocode-only", action="store_true")
    group.add_argument("--build-only", action="store_true")
    args = parser.parse_args()

    if args.geocode_only:
        geocode_all()
    elif args.build_only:
        build_map_html()
    else:
        geocode_all()
        build_map_html()


if __name__ == "__main__":
    main()
