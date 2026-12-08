"""Fetch recent 28Hse Green Form (未補地價) listings for 5-10y Urban/Ext-Urban HOS/GSH courts
and build a self-contained interactive HTML page.

Modes:
  --fetch-only  Query 28Hse dosearch API and save data/28hse_listings.json
  --build-only  Generate hos_listings.html from data/28hse_listings.json
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parent.parent
COURTS_JSON = ROOT_DIR / "data" / "all_secondary_market_courts.json"
LISTINGS_JSON = ROOT_DIR / "data" / "28hse_listings.json"
OUTPUT_HTML = ROOT_DIR / "hos_listings.html"

DOSEARCH_URL = "https://www.28hse.com/property/dosearch"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.28hse.com/buy/apartment",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

REF_YEAR = 2026
REF_MONTH = 12


def compute_age_years(year: int | None, month: int | None) -> float | None:
    if year is None or month is None:
        return None
    return round((REF_YEAR * 12 + REF_MONTH - (year * 12 + month)) / 12, 1)


def load_target_courts() -> list[dict[str, Any]]:
    """Select Urban & Extended Urban HOS/GSH courts with 2017-2021 intake and >420 sq ft."""
    rows = json.loads(COURTS_JSON.read_text(encoding="utf-8"))
    selected: list[dict[str, Any]] = []
    for r in rows:
        if r.get("tc_region") not in ("市區", "擴展市區"):
            continue
        iy = r.get("intake_year")
        smax = r.get("saleable_sqft_max")
        if iy is None or smax is None:
            continue
        if 2017 <= iy <= 2021 and smax > 420:
            r_copy = dict(r)
            r_copy["age_years"] = compute_age_years(iy, r.get("intake_month"))
            selected.append(r_copy)

    selected.sort(
        key=lambda r: (
            0 if r["tc_region"] == "市區" else 1,
            0 if r["scheme"] == "HOS" else 1,
            r["tc_district"],
            r.get("age_years") or 99,
            r["tc_name"],
        )
    )
    return selected


def post_dosearch(search_text: str, page: int, use_search_tags: bool = True) -> dict[str, Any]:
    """Call 28Hse /property/dosearch endpoint and return parsed JSON."""
    inner_params = {
        "page": str(page),
        "searchText": search_text,
        "buyRent": "buy",
        "mobilePageChannel": "apartment",
        "propertyDoSearchVersion": "2.0",
        "sortBy": "latest",
        "mainType": "5",
        "areaOption": "sales",
        "areaRange_low": "421",
    }
    if use_search_tags:
        inner_params["searchTags"] = "151"

    inner_query = urlencode(inner_params)
    body = urlencode({"form_data": inner_query}).encode("utf-8")
    req = Request(DOSEARCH_URL, data=body, headers=HEADERS, method="POST")
    with urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def parse_price_wan(price_text: str) -> float | None:
    m = re.search(r"\$([\d,]+(?:\.\d+)?)\s*萬", price_text)
    if not m:
        return None
    return float(m.group(1).replace(",", ""))


def parse_saleable_sqft(text: str) -> int | None:
    m = re.search(r"實用面積[:：]\s*([\d,]+)\s*呎", text)
    if not m:
        return None
    return int(m.group(1).replace(",", ""))


def parse_unit_price(text: str) -> int | None:
    m = re.search(r"@\s*([\d,]+)\s*元", text)
    if not m:
        return None
    return int(m.group(1).replace(",", ""))


def extract_estate_info(soup: BeautifulSoup, court_name: str) -> tuple[str, str]:
    """Extract estate intro paragraph and 28Hse estate detail URL."""
    intro = ""
    estate_url = ""
    for seg in soup.select(".ui.segment"):
        h3 = seg.find("h3", class_="ui")
        if h3 and court_name in h3.get_text():
            paras = [p.get_text(" ", strip=True) for p in seg.find_all("p")]
            if paras:
                intro = paras[0]
            for a in seg.find_all("a", href=True):
                if "/estate/detail/" in a["href"]:
                    estate_url = a["href"]
                    break
            break
    return intro, estate_url


def parse_cards(
    soup: BeautifulSoup, court_name: str, require_unpaid_label: bool = False
) -> list[dict[str, Any]]:
    """Parse and filter .property_item cards from 28Hse result HTML."""
    results: list[dict[str, Any]] = []
    for card in soup.select(".property_item"):
        dist_el = card.select_one(".district_area")
        dist_text = dist_el.get_text(" ", strip=True) if dist_el else ""
        if court_name not in dist_text:
            continue

        a_title = card.select_one(".header a.detail_page")
        if not a_title:
            continue
        url = a_title.get("href", "").strip()
        if url.startswith("/"):
            url = f"https://www.28hse.com{url}"
        prop_id = str(a_title.get("attr1") or "").strip()
        if not prop_id:
            m_id = re.search(r"property-(\d+)", url)
            prop_id = m_id.group(1) if m_id else url

        title = re.sub(r"\s+", " ", a_title.get_text(strip=True))
        full_text = " | ".join(card.get_text("\n", strip=True).splitlines())

        saleable_sqft = parse_saleable_sqft(full_text)
        if saleable_sqft is None or saleable_sqft <= 420:
            continue

        unit_price = parse_unit_price(full_text)

        # Extract unit info (e.g. B座 中層) from district_area or surrounding text
        unit_info = ""
        if dist_el:
            raw_parts = [p.strip() for p in dist_el.get_text("\n").splitlines() if p.strip()]
            # Typical: [district, court_name, unit_info]
            filtered_parts = [p for p in raw_parts if court_name not in p]
            if len(filtered_parts) >= 2:
                unit_info = re.sub(r"\s+", " ", filtered_parts[-1])
            elif len(filtered_parts) == 1 and any(k in filtered_parts[0] for k in ("座", "層", "室", "樓")):
                unit_info = re.sub(r"\s+", " ", filtered_parts[0])

        # Labels
        raw_labels = [re.sub(r"\s+", " ", el.get_text(strip=True)) for el in card.select(".ui.label")]
        price_text = ""
        posted_time = ""
        agency = ""
        clean_labels: list[str] = []
        is_top = False

        for lbl in raw_labels:
            if not lbl or lbl.isdigit():
                continue
            if lbl == "置頂":
                is_top = True
                continue
            if "刊登" in lbl:
                posted_time = lbl
                continue
            if lbl.startswith("售 ") or ("$" in lbl and "萬" in lbl):
                if not price_text:
                    price_text = lbl
                continue
            clean_labels.append(lbl)

        # Fallback price search in full text
        if not price_text:
            m_p = re.search(r"售\s*\$[\d,]+(?:\.\d+)?\s*萬元?", full_text)
            if m_p:
                price_text = m_p.group(0)

        if "已補地價" in clean_labels:
            continue
        is_green_form = "未補地價" in clean_labels
        if require_unpaid_label and not is_green_form:
            continue

        # Agency (often appears in .agency_name or .agent_info or after @unit_price)
        ag_el = card.select_one(".agency_name, .agent_name, .company_name")
        if ag_el:
            agency = re.sub(r"\s+", " ", ag_el.get_text(strip=True))
        else:
            m_ag = re.search(r"@[\d,]+\s*元\s*\|\s*([^|]+)", full_text)
            if m_ag:
                cand = m_ag.group(1).strip()
                if not cand.startswith("售"):
                    agency = cand

        results.append(
            {
                "property_id": prop_id,
                "url": url,
                "title": title,
                "price_text": price_text,
                "price_wan": parse_price_wan(price_text),
                "saleable_sqft": saleable_sqft,
                "unit_price": unit_price,
                "unit_info": unit_info,
                "posted_time": posted_time,
                "agency": agency,
                "labels": clean_labels,
                "is_green_form": is_green_form,
                "is_top": is_top,
            }
        )
    return results


def has_next_page(soup: BeautifulSoup) -> bool:
    plus_btn = soup.select_one(".menu.pagination a.item[attr1='plus']")
    if not plus_btn:
        return False
    classes = plus_btn.get("class") or []
    return "disabled" not in classes


def fetch_court_listings(
    court: dict[str, Any], use_search_tags: bool = True, max_items: int = 10, max_pages: int = 3
) -> dict[str, Any]:
    """Fetch up to max_items qualifying listings for a single court."""
    name = court["tc_name"]
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    estate_intro = ""
    estate_28hse_url = ""
    pages_fetched = 0

    for page in range(1, max_pages + 1):
        resp = post_dosearch(name, page=page, use_search_tags=use_search_tags)
        pages_fetched += 1
        res_html = (resp.get("data") or {}).get("results", {}).get("resultContentHtml", "")
        if not res_html:
            break

        soup = BeautifulSoup(res_html, "html.parser")
        if page == 1:
            estate_intro, estate_28hse_url = extract_estate_info(soup, name)

        raw_cards = soup.select(".property_item")
        if not raw_cards:
            break

        parsed = parse_cards(soup, name, require_unpaid_label=not use_search_tags)
        for item in parsed:
            if item["property_id"] in seen_ids:
                continue
            seen_ids.add(item["property_id"])
            collected.append(item)
            if len(collected) >= max_items:
                break

        if len(collected) >= max_items or not has_next_page(soup):
            break
        time.sleep(0.6)

    # Sort: newest non-pinned order is already 'latest' from 28Hse, keep server order
    return {
        "court": court,
        "estate_intro": estate_intro,
        "estate_28hse_url": estate_28hse_url,
        "listing_count": len(collected),
        "listings": collected[:max_items],
        "pages_fetched": pages_fetched,
        "used_search_tags": use_search_tags,
    }


def fetch_all() -> None:
    courts = load_target_courts()
    print(f"Loaded {len(courts)} target courts (5-10y Urban/Ext-Urban, >420 sq ft).")

    # Probe first court with searchTags=151 vs fallback
    use_search_tags = True
    first_res = fetch_court_listings(courts[0], use_search_tags=True)
    if first_res["listing_count"] == 0:
        time.sleep(0.6)
        fallback_res = fetch_court_listings(courts[0], use_search_tags=False)
        if fallback_res["listing_count"] > 0:
            use_search_tags = False
            first_res = fallback_res
            print("Fallback: omitting searchTags=151 and filtering 未補地價 client-side.")

    all_results = [first_res]
    print(f"[1/{len(courts)}] {courts[0]['tc_name']}: {first_res['listing_count']} listings")

    for idx, court in enumerate(courts[1:], start=2):
        time.sleep(0.6)
        res = fetch_court_listings(court, use_search_tags=use_search_tags)
        # If searchTags=151 yielded 0 for this court, double-check without searchTags just in case
        if res["listing_count"] == 0 and use_search_tags:
            time.sleep(0.6)
            fb = fetch_court_listings(court, use_search_tags=False)
            if fb["listing_count"] > 0:
                res = fb
        all_results.append(res)
        print(f"[{idx}/{len(courts)}] {court['tc_name']} ({court['tc_district']}): {res['listing_count']} listings")

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "criteria": {
            "market": "綠表居屋第二市場（未補地價）",
            "regions": ["市區", "擴展市區"],
            "min_saleable_sqft": 421,
            "intake_year_range": [2017, 2021],
            "age_years_range": "5-10 年",
            "max_listings_per_court": 10,
        },
        "total_courts": len(all_results),
        "total_listings": sum(r["listing_count"] for r in all_results),
        "courts": all_results,
    }
    LISTINGS_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {payload['total_listings']} listings across {payload['total_courts']} courts -> {LISTINGS_JSON}")


def esc(val: Any) -> str:
    return html_lib.escape("" if val is None else str(val), quote=True)


def build_html() -> None:
    data = json.loads(LISTINGS_JSON.read_text(encoding="utf-8"))
    courts_data: list[dict[str, Any]] = data["courts"]

    urban_nav: list[str] = []
    ext_nav: list[str] = []
    court_sections: list[str] = []

    for idx, entry in enumerate(courts_data, start=1):
        c = entry["court"]
        listings = entry["listings"]
        cnt = entry["listing_count"]
        sec_id = f"court-{idx}"
        scheme_label = "居屋 HOS" if c["scheme"] == "HOS" else "綠置居 GSH"
        scheme_cls = "badge-hos" if c["scheme"] == "HOS" else "badge-gsh"

        nav_pill = (
            f'<a class="nav-pill" href="#{sec_id}" '
            f'data-region="{esc(c["tc_region"])}" data-scheme="{esc(c["scheme"])}">'
            f'<span class="pill-name">{esc(c["tc_name"])}</span>'
            f'<span class="pill-dist">{esc(c["tc_district"])}</span>'
            f'<span class="pill-cnt {"cnt-zero" if cnt == 0 else ""}">{cnt}</span>'
            f"</a>"
        )
        if c["tc_region"] == "市區":
            urban_nav.append(nav_pill)
        else:
            ext_nav.append(nav_pill)

        # Listing rows
        if listings:
            rows_html: list[str] = []
            for li_idx, item in enumerate(listings, start=1):
                price_disp = esc(item["price_text"]) if item["price_text"] else (
                    f'售 ${item["price_wan"]:g} 萬' if item["price_wan"] else "—"
                )
                unit_p_disp = f'@{item["unit_price"]:,}' if item["unit_price"] else "—"
                area_disp = f'{item["saleable_sqft"]:,} 呎' if item["saleable_sqft"] else "—"
                tags_html = "".join(
                    f'<span class="tag {"tag-green" if lb == "未補地價" else ""}">{esc(lb)}</span>'
                    for lb in item["labels"]
                    if lb not in ("居屋",)
                )
                pin_badge = '<span class="tag tag-pin">置頂</span>' if item.get("is_top") else ""
                posted_disp = esc(item["posted_time"]) if item["posted_time"] else "近期"
                unit_info_disp = esc(item["unit_info"]) if item["unit_info"] else "—"
                agency_disp = esc(item["agency"]) if item["agency"] else "—"
                search_blob = " ".join(
                    [c["tc_name"], c["tc_district"], c["tc_sub_district"], item["title"], item["unit_info"], " ".join(item["labels"])]
                ).lower()

                rows_html.append(
                    f'<tr class="listing-row" data-area="{item["saleable_sqft"] or 0}" data-text="{esc(search_blob)}">'
                    f'<td class="col-idx">{li_idx}</td>'
                    f'<td class="col-title">'
                    f'<a class="listing-link" href="{esc(item["url"])}" target="_blank" rel="noopener noreferrer">{esc(item["title"])}</a>'
                    f'<div class="tag-row">{pin_badge}{tags_html}</div>'
                    f"</td>"
                    f'<td class="col-area"><strong>{area_disp}</strong></td>'
                    f'<td class="col-price"><strong class="price-val">{price_disp}</strong><div class="sub-val">{unit_p_disp}/呎</div></td>'
                    f'<td class="col-unit">{unit_info_disp}<div class="sub-val">{agency_disp}</div></td>'
                    f'<td class="col-time">{posted_disp}</td>'
                    f"</tr>"
                )
            table_block = (
                '<div class="table-wrap"><table class="listing-table">'
                "<thead><tr>"
                '<th>#</th><th>放盤標題與標籤（點擊打開 28Hse 詳情）</th><th>實用面積</th><th>叫價 / 呎價</th><th>座數樓層 / 代理</th><th>刊登</th>'
                "</tr></thead>"
                f'<tbody>{"".join(rows_html)}</tbody></table></div>'
            )
        else:
            table_block = (
                '<div class="empty-note">'
                f'目前 28Hse 暫無「{esc(c["tc_name"])}」符合（未補地價且實用面積 &gt; 420 呎）的在售放盤，'
                f'可直接點擊上方「28Hse 屋苑專頁」查看最新放盤或成交記錄。'
                "</div>"
            )

        intro_html = f'<p class="estate-intro">{esc(entry["estate_intro"])}</p>' if entry["estate_intro"] else ""
        hse_estate_link = (
            f'<a class="ext-btn ext-28hse" href="{esc(entry["estate_28hse_url"])}" target="_blank" rel="noopener noreferrer">28Hse 屋苑專頁</a>'
            if entry["estate_28hse_url"]
            else f'<a class="ext-btn ext-28hse" href="https://www.28hse.com/buy/apartment/housetype-non_free_market" target="_blank" rel="noopener noreferrer">28Hse 未補地價專頁</a>'
        )
        ha_detail_link = (
            f'<a class="ext-btn" href="{esc(c["detail_url"])}" target="_blank" rel="noopener noreferrer">房委會屋苑資料</a>'
            if c.get("detail_url")
            else ""
        )
        ha_plan_link = (
            f'<a class="ext-btn" href="{esc(c["floorplan_url"])}" target="_blank" rel="noopener noreferrer">房委會圖則</a>'
            if c.get("floorplan_url")
            else ""
        )

        count_note = (
            f"顯示最近 {cnt} 個放盤" if cnt == 10 else f"目前 28Hse 符合條件共 {cnt} 個放盤"
        )
        disc_disp = f'{c["discount_raw"]}%' if c.get("discount_raw") else "—"

        court_sections.append(
            f'<section class="court-card" id="{sec_id}" '
            f'data-region="{esc(c["tc_region"])}" data-scheme="{esc(c["scheme"])}" '
            f'data-court-text="{esc((c["tc_name"] + " " + c["tc_district"] + " " + c["tc_sub_district"]).lower())}">'
            f'<div class="court-head">'
            f'<div class="court-title-group">'
            f'<span class="scheme-badge {scheme_cls}">{scheme_label}</span>'
            f'<span class="region-badge">{esc(c["tc_region"])} · {esc(c["tc_district"])}（{esc(c["tc_sub_district"])}）</span>'
            f'<h2>{esc(c["tc_name"])} <span class="en-name">{esc(c["en_name"])}</span></h2>'
            f"</div>"
            f'<div class="court-actions">{hse_estate_link}{ha_detail_link}{ha_plan_link}</div>'
            f"</div>"
            f'<div class="meta-grid">'
            f'<div><span class="meta-k">入伙 / 樓齡</span><span class="meta-v">{esc(c["date_of_intake"])}（約 {c["age_years"]} 年）</span></div>'
            f'<div><span class="meta-k">全苑實用面積</span><span class="meta-v">{c["saleable_sqft_min"]} – {c["saleable_sqft_max"]} 呎</span></div>'
            f'<div><span class="meta-k">規模</span><span class="meta-v">{c["blocks"]} 座 / {c["flats"]:,} 伙</span></div>'
            f'<div><span class="meta-k">首次折扣率</span><span class="meta-v">{esc(disc_disp)}</span></div>'
            f'<div><span class="meta-k">28Hse 放盤</span><span class="meta-v count-highlight">{esc(count_note)}</span></div>'
            f"</div>"
            f"{intro_html}"
            f"{table_block}"
            f"</section>"
        )

    page_html = f"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>綠表居屋第二市場（未補地價）近期放盤彙總 — 28Hse</title>
<style>
  :root {{
    --bg: #f5f7fa;
    --card: #ffffff;
    --text: #1c2430;
    --muted: #5a6577;
    --border: #dce2ea;
    --primary: #145374;
    --primary-dark: #0e3d56;
    --accent: #b83b5e;
    --green: #1b7a43;
    --green-bg: #e8f5ee;
    --hos-bg: #e7f1f8;
    --gsh-bg: #e9f6ee;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Microsoft JhengHei", "PingFang HK", "Noto Sans TC", -apple-system, BlinkMacSystemFont, sans-serif;
    font-size: 16px;
    line-height: 1.55;
  }}
  .container {{
    max-width: 1200px;
    margin: 0 auto;
    padding: 20px 16px 60px;
  }}
  .hero {{
    background: linear-gradient(135deg, #145374 0%, #0e3d56 100%);
    color: #fff;
    border-radius: 14px;
    padding: 24px 26px;
    margin-bottom: 18px;
    box-shadow: 0 6px 20px rgba(14, 61, 86, 0.16);
  }}
  .hero h1 {{
    margin: 0 0 8px;
    font-size: 26px;
    line-height: 1.3;
  }}
  .hero p {{
    margin: 4px 0;
    color: #e4eff7;
    font-size: 15px;
  }}
  .hero-stats {{
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-top: 14px;
  }}
  .stat-chip {{
    background: rgba(255, 255, 255, 0.16);
    border: 1px solid rgba(255, 255, 255, 0.25);
    border-radius: 999px;
    padding: 5px 14px;
    font-size: 14px;
    font-weight: 600;
  }}
  .panel {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 18px;
    margin-bottom: 18px;
  }}
  .filter-bar {{
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: center;
  }}
  .filter-group {{
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }}
  .filter-label {{
    font-weight: 700;
    font-size: 14px;
    color: var(--muted);
    margin-right: 2px;
  }}
  .f-btn {{
    border: 1px solid var(--border);
    background: #fff;
    color: var(--text);
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 14px;
    cursor: pointer;
    font-family: inherit;
  }}
  .f-btn:hover {{ background: #eef3f8; }}
  .f-btn.active {{
    background: var(--primary);
    color: #fff;
    border-color: var(--primary);
    font-weight: 700;
  }}
  .search-input {{
    flex: 1 1 220px;
    min-width: 200px;
    padding: 8px 12px;
    border: 1px solid #c3cdd9;
    border-radius: 8px;
    font-size: 15px;
    font-family: inherit;
  }}
  .dir-title {{
    font-size: 15px;
    font-weight: 700;
    margin: 10px 0 8px;
    color: var(--primary-dark);
  }}
  .dir-title:first-child {{ margin-top: 0; }}
  .nav-pills {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .nav-pill {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    text-decoration: none;
    color: var(--text);
    background: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 14px;
    transition: all 0.15s;
  }}
  .nav-pill:hover {{
    border-color: var(--primary);
    background: #edf4fa;
  }}
  .pill-name {{ font-weight: 700; }}
  .pill-dist {{ color: var(--muted); font-size: 13px; }}
  .pill-cnt {{
    background: var(--primary);
    color: #fff;
    font-size: 12px;
    font-weight: 700;
    padding: 1px 7px;
    border-radius: 999px;
  }}
  .pill-cnt.cnt-zero {{ background: #9aa5b5; }}
  .court-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 20px;
    margin-bottom: 20px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }}
  .court-head {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 12px;
  }}
  .court-title-group h2 {{
    margin: 6px 0 0;
    font-size: 22px;
    color: var(--primary-dark);
  }}
  .en-name {{
    font-size: 15px;
    font-weight: 400;
    color: var(--muted);
    margin-left: 6px;
  }}
  .scheme-badge, .region-badge {{
    display: inline-block;
    font-size: 13px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 6px;
    margin-right: 6px;
  }}
  .badge-hos {{ background: var(--hos-bg); color: #0e4a73; }}
  .badge-gsh {{ background: var(--gsh-bg); color: var(--green); }}
  .region-badge {{ background: #f1f4f8; color: #3d4858; }}
  .court-actions {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }}
  .ext-btn {{
    display: inline-block;
    text-decoration: none;
    font-size: 13px;
    font-weight: 600;
    padding: 6px 11px;
    border-radius: 7px;
    border: 1px solid #c5d1df;
    color: var(--primary-dark);
    background: #f7fafd;
  }}
  .ext-btn:hover {{ background: #e8f1fa; }}
  .ext-28hse {{
    background: #fff5f7;
    border-color: #e6b8c4;
    color: #961e40;
  }}
  .ext-28hse:hover {{ background: #fde8ee; }}
  .meta-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: 10px 14px;
    margin: 12px 0;
    padding: 10px 12px;
    background: #f8fafc;
    border-radius: 8px;
  }}
  .meta-k {{
    display: block;
    font-size: 12px;
    color: var(--muted);
  }}
  .meta-v {{
    font-size: 15px;
    font-weight: 700;
  }}
  .count-highlight {{ color: var(--primary); }}
  .estate-intro {{
    margin: 8px 0 14px;
    font-size: 14px;
    color: #3f4b5b;
    background: #fcfcfd;
    border-left: 3px solid #cbd6e2;
    padding: 6px 12px;
  }}
  .table-wrap {{ overflow-x: auto; }}
  .listing-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 15px;
  }}
  .listing-table th {{
    text-align: left;
    background: #f1f5f9;
    color: #334155;
    font-size: 13px;
    padding: 9px 10px;
    border-bottom: 2px solid var(--border);
    white-space: nowrap;
  }}
  .listing-table td {{
    padding: 11px 10px;
    border-bottom: 1px solid #edf1f5;
    vertical-align: top;
  }}
  .listing-table tr:hover td {{ background: #fafcff; }}
  .col-idx {{ width: 34px; color: var(--muted); font-weight: 700; }}
  .col-area, .col-price, .col-time {{ white-space: nowrap; }}
  .listing-link {{
    color: #0b5394;
    font-weight: 700;
    text-decoration: none;
    font-size: 15px;
    display: inline-block;
    margin-bottom: 5px;
  }}
  .listing-link:hover {{ text-decoration: underline; color: var(--accent); }}
  .listing-link:visited {{ color: #5b3a82; }}
  .tag-row {{ display: flex; flex-wrap: wrap; gap: 5px; }}
  .tag {{
    font-size: 12px;
    padding: 1px 7px;
    border-radius: 4px;
    background: #eef2f6;
    color: #3b4656;
  }}
  .tag-green {{
    background: var(--green-bg);
    color: var(--green);
    font-weight: 700;
  }}
  .tag-pin {{
    background: #fff3cd;
    color: #856404;
    font-weight: 700;
  }}
  .price-val {{ color: #b42318; font-size: 16px; }}
  .sub-val {{ font-size: 13px; color: var(--muted); margin-top: 2px; }}
  .empty-note {{
    padding: 14px;
    background: #fff9ec;
    border: 1px solid #f4dfb4;
    border-radius: 8px;
    color: #7a570c;
    font-size: 15px;
  }}
  .hidden {{ display: none !important; }}
  .back-top {{
    position: fixed;
    right: 20px;
    bottom: 20px;
    background: var(--primary);
    color: #fff;
    text-decoration: none;
    padding: 10px 15px;
    border-radius: 999px;
    font-size: 14px;
    font-weight: 700;
    box-shadow: 0 4px 12px rgba(0,0,0,0.2);
  }}
  @media (max-width: 720px) {{
    .hero h1 {{ font-size: 21px; }}
    .court-card {{ padding: 14px; }}
    .listing-table {{ font-size: 14px; }}
  }}
</style>
</head>
<body id="top">
<div class="container">
  <header class="hero">
    <h1>綠表居屋第二市場（未補地價）近期放盤彙總</h1>
    <p>數據來源：香港房屋委員會屋苑名單 ＋ 28Hse 香港屋網近期放盤（按最新排序，每屋苑最多收錄 10 條）</p>
    <p>篩選條件：市區及擴展市區 · 實用面積 &gt; 420 平方呎 · 2017–2021 年入伙（樓齡約 5–10 年）· 僅收錄未補地價／排除已補地價盤</p>
    <div class="hero-stats">
      <span class="stat-chip">更新時間：{esc(data["generated_at"])}</span>
      <span class="stat-chip" id="stat-courts">屋苑數：{data["total_courts"]} 個</span>
      <span class="stat-chip" id="stat-listings">放盤連結總數：{data["total_listings"]} 條</span>
    </div>
  </header>

  <section class="panel">
    <div class="filter-bar">
      <div class="filter-group" data-filter="region">
        <span class="filter-label">區域：</span>
        <button type="button" class="f-btn active" data-val="ALL">全部</button>
        <button type="button" class="f-btn" data-val="市區">市區</button>
        <button type="button" class="f-btn" data-val="擴展市區">擴展市區</button>
      </div>
      <div class="filter-group" data-filter="scheme">
        <span class="filter-label">類別：</span>
        <button type="button" class="f-btn active" data-val="ALL">全部</button>
        <button type="button" class="f-btn" data-val="HOS">居屋 (HOS)</button>
        <button type="button" class="f-btn" data-val="GSH">綠置居 (GSH)</button>
      </div>
      <div class="filter-group" data-filter="minArea">
        <span class="filter-label">實用面積：</span>
        <button type="button" class="f-btn active" data-val="421">&gt; 420 呎</button>
        <button type="button" class="f-btn" data-val="450">≥ 450 呎</button>
        <button type="button" class="f-btn" data-val="500">≥ 500 呎</button>
        <button type="button" class="f-btn" data-val="550">≥ 550 呎</button>
      </div>
      <input type="search" id="kw-search" class="search-input" placeholder="搜尋屋苑名、地區或關鍵字（如：海景、3房、近地鐵）">
    </div>
  </section>

  <section class="panel">
    <div class="dir-title">市區屋苑快速跳轉</div>
    <div class="nav-pills">{"".join(urban_nav)}</div>
    <div class="dir-title">擴展市區屋苑快速跳轉</div>
    <div class="nav-pills">{"".join(ext_nav)}</div>
  </section>

  <main id="courts-container">
    {"".join(court_sections)}
  </main>
</div>

<a href="#top" class="back-top">↑ 返回頂部</a>

<script>
(function() {{
  const state = {{ region: 'ALL', scheme: 'ALL', minArea: 421, kw: '' }};
  const cards = Array.from(document.querySelectorAll('.court-card'));
  const pills = Array.from(document.querySelectorAll('.nav-pill'));
  const statCourts = document.getElementById('stat-courts');
  const statListings = document.getElementById('stat-listings');

  function applyFilters() {{
    let visibleCourts = 0;
    let visibleListings = 0;
    const kw = state.kw.trim().toLowerCase();

    cards.forEach((card, idx) => {{
      const regOk = state.region === 'ALL' || card.dataset.region === state.region;
      const schOk = state.scheme === 'ALL' || card.dataset.scheme === state.scheme;
      const courtMatchesKw = !kw || card.dataset.courtText.includes(kw);

      let rowMatchCount = 0;
      const rows = Array.from(card.querySelectorAll('.listing-row'));
      rows.forEach(row => {{
        const area = parseInt(row.dataset.area || '0', 10);
        const areaOk = area >= state.minArea;
        const kwOk = !kw || courtMatchesKw || (row.dataset.text || '').includes(kw);
        const showRow = areaOk && kwOk;
        row.classList.toggle('hidden', !showRow);
        if (showRow) rowMatchCount++;
      }});

      const showCard = regOk && schOk && (rows.length === 0 ? courtMatchesKw : (rowMatchCount > 0 || (state.minArea <= 421 && courtMatchesKw)));
      card.classList.toggle('hidden', !showCard);
      if (pills[idx]) {{
        pills[idx].classList.toggle('hidden', !(regOk && schOk && (!kw || showCard)));
      }}
      if (showCard) {{
        visibleCourts++;
        visibleListings += rowMatchCount;
      }}
    }});

    statCourts.textContent = '顯示屋苑：' + visibleCourts + ' 個';
    statListings.textContent = '顯示放盤：' + visibleListings + ' 條';
  }}

  document.querySelectorAll('.filter-group').forEach(group => {{
    const key = group.dataset.filter;
    group.addEventListener('click', e => {{
      const btn = e.target.closest('.f-btn');
      if (!btn) return;
      group.querySelectorAll('.f-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      state[key] = key === 'minArea' ? parseInt(btn.dataset.val, 10) : btn.dataset.val;
      applyFilters();
    }});
  }});

  document.getElementById('kw-search').addEventListener('input', e => {{
    state.kw = e.target.value || '';
    applyFilters();
  }});
}})();
</script>
</body>
</html>
"""
    OUTPUT_HTML.write_text(page_html, encoding="utf-8")
    print(f"Generated {OUTPUT_HTML} ({len(page_html):,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch 28Hse listings & build HTML summary page.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--fetch-only", action="store_true", help="Only fetch listings from 28Hse.")
    group.add_argument("--build-only", action="store_true", help="Only build HTML from saved JSON.")
    args = parser.parse_args()

    if args.fetch_only:
        fetch_all()
    elif args.build_only:
        build_html()
    else:
        fetch_all()
        build_html()


if __name__ == "__main__":
    main()
