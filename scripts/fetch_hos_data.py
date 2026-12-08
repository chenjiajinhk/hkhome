"""Fetch and normalize HK Housing Authority Secondary Market available courts data.

Supports two modes:
  --download-only  Download official HOS, GSH, and TPS JSON files to data/raw/
  --process-only   Parse local data/raw/*.json and output cleaned CSV/JSON in data/
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

BASE_URL = "https://www.housingauthority.gov.hk"
ROOT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT_DIR / "data" / "raw"
DATA_DIR = ROOT_DIR / "data"

SCHEMES: dict[str, dict[str, str]] = {
    "HOS": {
        "index_url": f"{BASE_URL}/json/avail-hos/available_hos_index.json",
        "detail_url": f"{BASE_URL}/json/avail-hos/detail/available_hos_courts_districtKey.json",
        "index_file": "available_hos_index.json",
        "detail_file": "available_hos_courts_districtKey.json",
        "output_stem": "hos_courts",
    },
    "GSH": {
        "index_url": f"{BASE_URL}/json/avail-gsh/available_gsh_index.json",
        "detail_url": f"{BASE_URL}/json/avail-gsh/detail/available_gsh_courts_districtKey.json",
        "index_file": "available_gsh_index.json",
        "detail_file": "available_gsh_courts_districtKey.json",
        "output_stem": "gsh_courts",
    },
    "TPS": {
        "index_url": f"{BASE_URL}/json/avail-tps/available_tps_index.json",
        "detail_url": f"{BASE_URL}/json/avail-tps/detail/available_tps_estates_districtKey.json",
        "index_file": "available_tps_index.json",
        "detail_file": "available_tps_estates_districtKey.json",
        "output_stem": "tps_estates",
    },
}

DISPLAY_ORDER: dict[str, int] = {
    "Eastern": 1,
    "Southern": 2,
    "Yau Tsim Mong": 3,
    "Kwun Tong": 4,
    "Wong Tai Sin": 5,
    "Kowloon City": 6,
    "Sham Shui Po": 7,
    "Tung Chung": 8,
    "Tseung Kwan O": 9,
    "Sha Tin": 10,
    "Kwai Tsing": 11,
    "Tsuen Wan": 12,
    "Tuen Mun": 13,
    "Yuen Long": 14,
    "Tai Po": 15,
    "North": 16,
    "Islands": 17,
    "Islands (excluding Tung Chung)": 17,
}

NEW_TERRITORIES_DISTS = {"Tuen Mun", "Yuen Long", "Tai Po", "North"}
EXTENDED_URBAN_DISTS = {"Tseung Kwan O", "Sha Tin", "Kwai Tsing", "Tsuen Wan", "Tung Chung"}

KNOWN_RAW_KEYS = {
    "phase",
    "scSubDistrictName",
    "tcSubDistrictName",
    "enSubDistrictName",
    "sqftFloorArea",
    "sqmFloorArea",
    "approRngDiscount",
    "scName",
    "tcName",
    "enName",
    "noOFBlocks",
    "noOFFlats",
    "dateOfIntake",
    "propertyType",
    "estKey",
    "aplySysId",
}

CORE_COLUMNS = [
    "scheme",
    "last_revision_date",
    "tc_region",
    "sc_region",
    "en_region",
    "tc_district",
    "sc_district",
    "en_district",
    "tc_sub_district",
    "sc_sub_district",
    "en_sub_district",
    "tc_name",
    "sc_name",
    "en_name",
    "phase",
    "date_of_intake",
    "intake_year",
    "intake_month",
    "intake_ym",
    "blocks",
    "flats",
    "sqm_floor_area_raw",
    "gross_sqm_min",
    "gross_sqm_max",
    "saleable_sqm_min",
    "saleable_sqm_max",
    "sqft_floor_area_raw",
    "gross_sqft_min",
    "gross_sqft_max",
    "saleable_sqft_min",
    "saleable_sqft_max",
    "discount_raw",
    "discount_min_pct",
    "discount_max_pct",
    "property_type",
    "est_key",
    "aply_sys_id",
    "dist_key",
    "detail_url",
    "floorplan_url",
]


def clean_str(val: Any) -> str:
    """Convert value to stripped string, collapsing internal newlines/tabs."""
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def download_json(url: str, dest: Path) -> Any:
    """Fetch JSON from url, validate it parses cleanly, and write UTF-8 to dest."""
    req = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json, text/plain, */*",
        },
    )
    with urlopen(req, timeout=30) as resp:
        raw_bytes = resp.read()
    text = raw_bytes.decode("utf-8")
    parsed = json.loads(text)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    return parsed


def download_all() -> None:
    """Download all scheme index and detail JSON files to RAW_DIR."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for scheme, cfg in SCHEMES.items():
        idx_path = RAW_DIR / cfg["index_file"]
        det_path = RAW_DIR / cfg["detail_file"]
        idx_data = download_json(cfg["index_url"], idx_path)
        det_data = download_json(cfg["detail_url"], det_path)
        count = sum(len(v) for v in det_data.values()) if isinstance(det_data, dict) else len(det_data)
        rev = idx_data.get("last-revision-date", "") if isinstance(idx_data, dict) else ""
        print(f"[{scheme}] Downloaded {count} entries (rev: {rev}) -> {det_path.name}")


def parse_intake_date(raw: str) -> tuple[int | None, int | None, str]:
    """Parse MM/YYYY date string into (year, month, YYYY-MM)."""
    s = clean_str(raw)
    if not s:
        return None, None, ""
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", s)
    if not m:
        return None, None, ""
    month = int(m.group(1))
    year = int(m.group(2))
    if not (1 <= month <= 12):
        return None, None, ""
    return year, month, f"{year:04d}-{month:02d}"


def parse_int(raw: str) -> int | None:
    """Parse integer string with optional commas."""
    s = clean_str(raw).replace(",", "")
    if not s:
        return None
    if re.fullmatch(r"\d+", s):
        return int(s)
    return None


def parse_num_range(raw: str, as_float: bool = True) -> tuple[float | int | None, float | int | None]:
    """Parse a single number or 'min - max' range string."""
    s = clean_str(raw).replace(",", "")
    if not s:
        return None, None
    num_pat = r"\d+(?:\.\d+)?"
    m = re.fullmatch(rf"({num_pat})(?:\s*[-–~]\s*({num_pat}))?", s)
    if not m:
        return None, None
    conv = float if as_float else int
    v1 = conv(m.group(1))
    v2 = conv(m.group(2)) if m.group(2) is not None else v1
    return v1, v2


def parse_floor_area(raw: str, as_float: bool = True) -> tuple[Any, Any, Any, Any]:
    """Parse 'gross_min - gross_max / saleable_min - saleable_max' strings."""
    s = clean_str(raw)
    if not s:
        return None, None, None, None
    if "/" in s:
        parts = s.split("/", 1)
        g_min, g_max = parse_num_range(parts[0], as_float=as_float)
        s_min, s_max = parse_num_range(parts[1], as_float=as_float)
        return g_min, g_max, s_min, s_max
    # Fallback if no slash
    s_min, s_max = parse_num_range(s, as_float=as_float)
    return None, None, s_min, s_max


def normalize_district_and_region(dist_meta: dict[str, str], en_sub_district: str) -> dict[str, Any]:
    """Apply official Housing Authority district/region normalization rules."""
    en_dist = clean_str(dist_meta.get("enDistName"))
    tc_dist = clean_str(dist_meta.get("tcDistName"))
    sc_dist = clean_str(dist_meta.get("scDistName"))

    if en_dist == "Sai Kung":
        en_dist = "Tseung Kwan O"
        tc_dist = "將軍澳"
        sc_dist = "将军澳"

    if en_dist == "Islands":
        if en_sub_district == "Tung Chung":
            en_dist = "Tung Chung"
            tc_dist = "東涌"
            sc_dist = "东涌"
            en_rgn, tc_rgn, sc_rgn = "Extended Urban", "擴展市區", "扩展市区"
        else:
            en_dist = "Islands (excluding Tung Chung)"
            tc_dist = "離島 (不包括東涌)"
            sc_dist = "离岛 (不包括东涌)"
            en_rgn, tc_rgn, sc_rgn = "Islands", "離島", "离岛"
    elif en_dist in NEW_TERRITORIES_DISTS:
        en_rgn, tc_rgn, sc_rgn = "New Territories", "新界", "新界"
    elif en_dist in EXTENDED_URBAN_DISTS:
        en_rgn, tc_rgn, sc_rgn = "Extended Urban", "擴展市區", "扩展市区"
    else:
        en_rgn, tc_rgn, sc_rgn = "Urban", "市區", "市区"

    return {
        "tc_region": tc_rgn,
        "sc_region": sc_rgn,
        "en_region": en_rgn,
        "tc_district": tc_dist,
        "sc_district": sc_dist,
        "en_district": en_dist,
        "_order": DISPLAY_ORDER.get(en_dist, 99),
    }


def process_scheme(scheme: str, cfg: dict[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Process a single scheme's local raw JSON files into normalized records."""
    idx_data = json.loads((RAW_DIR / cfg["index_file"]).read_text(encoding="utf-8"))
    det_data = json.loads((RAW_DIR / cfg["detail_file"]).read_text(encoding="utf-8"))

    last_rev = clean_str(idx_data.get("last-revision-date"))
    dist_map: dict[str, dict[str, str]] = {
        clean_str(d.get("distkey")): d for d in idx_data.get("district", [])
    }

    extra_keys: list[str] = []
    records: list[dict[str, Any]] = []

    for raw_dist_key, items in det_data.items():
        dist_key = clean_str(raw_dist_key)
        dist_meta = dist_map.get(dist_key, {})
        for item in items:
            for k in item.keys():
                if k not in KNOWN_RAW_KEYS and k not in extra_keys:
                    extra_keys.append(k)

            en_sub = clean_str(item.get("enSubDistrictName"))
            tc_sub = clean_str(item.get("tcSubDistrictName"))
            sc_sub = clean_str(item.get("scSubDistrictName"))
            loc = normalize_district_and_region(dist_meta, en_sub)

            date_raw = clean_str(item.get("dateOfIntake"))
            intake_year, intake_month, intake_ym = parse_intake_date(date_raw)

            sqm_raw = clean_str(item.get("sqmFloorArea"))
            g_sqm_min, g_sqm_max, s_sqm_min, s_sqm_max = parse_floor_area(sqm_raw, as_float=True)

            sqft_raw = clean_str(item.get("sqftFloorArea"))
            g_sqft_min, g_sqft_max, s_sqft_min, s_sqft_max = parse_floor_area(sqft_raw, as_float=False)

            disc_raw = clean_str(item.get("approRngDiscount"))
            d_min, d_max = parse_num_range(disc_raw, as_float=True)

            prop_type = clean_str(item.get("propertyType"))
            aply_sys_id = clean_str(item.get("aplySysId"))
            est_key = clean_str(item.get("estKey"))

            detail_url = (
                f"{BASE_URL}/tc/global-elements/estate-locator/detail.html"
                f"?propId={prop_type}&id={aply_sys_id}&dist={dist_key}"
                if aply_sys_id
                else ""
            )
            floorplan_url = (
                f"{BASE_URL}/tc/hostps_floorplan.html?language=tc&id={aply_sys_id}"
                if aply_sys_id
                else ""
            )

            rec: dict[str, Any] = {
                "scheme": scheme,
                "last_revision_date": last_rev,
                "tc_region": loc["tc_region"],
                "sc_region": loc["sc_region"],
                "en_region": loc["en_region"],
                "tc_district": loc["tc_district"],
                "sc_district": loc["sc_district"],
                "en_district": loc["en_district"],
                "tc_sub_district": tc_sub,
                "sc_sub_district": sc_sub,
                "en_sub_district": en_sub,
                "tc_name": clean_str(item.get("tcName")),
                "sc_name": clean_str(item.get("scName")),
                "en_name": clean_str(item.get("enName")),
                "phase": clean_str(item.get("phase")),
                "date_of_intake": date_raw,
                "intake_year": intake_year,
                "intake_month": intake_month,
                "intake_ym": intake_ym,
                "blocks": parse_int(item.get("noOFBlocks", "")),
                "flats": parse_int(item.get("noOFFlats", "")),
                "sqm_floor_area_raw": sqm_raw,
                "gross_sqm_min": g_sqm_min,
                "gross_sqm_max": g_sqm_max,
                "saleable_sqm_min": s_sqm_min,
                "saleable_sqm_max": s_sqm_max,
                "sqft_floor_area_raw": sqft_raw,
                "gross_sqft_min": g_sqft_min,
                "gross_sqft_max": g_sqft_max,
                "saleable_sqft_min": s_sqft_min,
                "saleable_sqft_max": s_sqft_max,
                "discount_raw": disc_raw,
                "discount_min_pct": d_min,
                "discount_max_pct": d_max,
                "property_type": prop_type,
                "est_key": est_key,
                "aply_sys_id": aply_sys_id,
                "dist_key": dist_key,
                "detail_url": detail_url,
                "floorplan_url": floorplan_url,
                "_order": loc["_order"],
            }
            for k in extra_keys:
                rec[f"extra_{k}"] = clean_str(item.get(k))
            records.append(rec)

    records.sort(key=lambda r: (r["_order"], r["tc_sub_district"], r["tc_name"], r["phase"]))
    for r in records:
        r.pop("_order", None)
    return records, extra_keys


def write_outputs(stem: str, records: list[dict[str, Any]], columns: list[str]) -> None:
    """Write normalized records as UTF-8-SIG CSV and UTF-8 JSON."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = DATA_DIR / f"{stem}.csv"
    json_path = DATA_DIR / f"{stem}.json"

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for r in records:
            row = {c: ("" if r.get(c) is None else r.get(c)) for c in columns}
            writer.writerow(row)

    json_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


def process_all() -> None:
    """Process all downloaded schemes and write individual and combined datasets."""
    all_records: list[dict[str, Any]] = []
    all_extra_cols: list[str] = []

    for scheme, cfg in SCHEMES.items():
        records, extra_keys = process_scheme(scheme, cfg)
        extra_cols = [f"extra_{k}" for k in extra_keys]
        for c in extra_cols:
            if c not in all_extra_cols:
                all_extra_cols.append(c)

        cols = CORE_COLUMNS + extra_cols
        write_outputs(cfg["output_stem"], records, cols)
        all_records.extend(records)
        print(f"[{scheme}] Wrote {len(records)} rows -> data/{cfg['output_stem']}.csv & .json (extra keys: {extra_keys})")

    combined_cols = CORE_COLUMNS + all_extra_cols
    all_records.sort(
        key=lambda r: (
            DISPLAY_ORDER.get(r["en_district"], 99),
            r["scheme"],
            r["tc_sub_district"],
            r["tc_name"],
            r["phase"],
        )
    )
    write_outputs("all_secondary_market_courts", all_records, combined_cols)
    print(f"[ALL] Wrote {len(all_records)} rows -> data/all_secondary_market_courts.csv & .json")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch & normalize HKHA Secondary Market courts data.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--download-only", action="store_true", help="Only download raw JSON files.")
    group.add_argument("--process-only", action="store_true", help="Only process existing raw JSON files.")
    args = parser.parse_args()

    if args.download_only:
        download_all()
    elif args.process_only:
        process_all()
    else:
        download_all()
        process_all()


if __name__ == "__main__":
    main()
