# station_suggestions.py
import math
import os
import sys
import json
from typing import List, Optional

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0088
    p = math.pi / 180.0
    dlat = (lat2 - lat1) * p
    dlon = (lon2 - lon1) * p
    a = (math.sin(dlat/2)**2 +
         math.cos(lat1*p) * math.cos(lat2*p) * math.sin(dlon/2)**2)
    return 2 * R * math.asin(math.sqrt(a))

def rank_candidates(
    site_lat: float,
    site_lon: float,
    stations_df,                     # pandas DataFrame with at least: ['station_id','station_name','lat','lon', ...]
    max_radius_km: float,
    force_any_distance: bool,
    max_candidates: int
):
    """
    Returns a DataFrame with columns:
      ['station_id','station_name','lat','lon','distance_km','hourly_pct','score'] (hourly_pct optional)
    """
    import pandas as pd
    df = stations_df.copy()

    # Compute distance
    df["distance_km"] = df.apply(
        lambda r: haversine_km(site_lat, site_lon, float(r["lat"]), float(r["lon"])), axis=1
    )

    # Try to use a precomputed coverage column if present
    coverage_col = None
    for candidate in ["hourly_pct", "coverage_pct", "availability_pct"]:
        if candidate in df.columns:
            coverage_col = candidate
            break

    # Filter by radius unless overruled
    if not force_any_distance:
        df = df[df["distance_km"] <= float(max_radius_km)]

    if df.empty:
        return df

    # Ranking: prefer nearer; with coverage if present
    if coverage_col:
        cov = df[coverage_col].astype(float).fillna(0.0).clip(0.0, 100.0) / 100.0
        dnorm = (df["distance_km"] + 1.0)
        df["score"] = (1.50 * cov) + (1.0 / dnorm)
        df = df.sort_values(["score", "distance_km"], ascending=[False, True])
    else:
        df["score"] = 1.0 / (df["distance_km"] + 1.0)
        df = df.sort_values(["distance_km"], ascending=[True])

    cols = ["station_id","station_name","lat","lon","distance_km","score"]
    if coverage_col and coverage_col not in cols:
        cols.insert(5, coverage_col)
    df = df.loc[:, [c for c in cols if c in df.columns]]
    return df.head(int(max_candidates))

def emit_console(site_name: str, site_lat: float, site_lon: float, suggestions_df, suggest_top: int):
    print(f"SUGGESTIONS for site: {site_name} ({site_lat:.5f}, {site_lon:.5f})")
    if suggestions_df.empty:
        print("  (no nearby stations to suggest)")
        return
    head = suggestions_df.head(int(suggest_top))
    for idx, row in head.reset_index(drop=True).iterrows():
        cov_text = ""
        if "hourly_pct" in row and not (row["hourly_pct"] is None or (isinstance(row["hourly_pct"], float) and math.isnan(row["hourly_pct"]))):
            cov_text = f", hourly_pct={float(row['hourly_pct']):.1f}%"
        print(f"  [{idx+1}] {row['station_id']} • {row.get('station_name','(name n/a)')} "
              f"• {float(row['distance_km']):.1f} km{cov_text}")

def emit_files(
    site_key: str,
    site_name: str,
    site_lat: float,
    site_lon: float,
    suggestions_df,
    csv_path: Optional[str] = None,
    jsonl_path: Optional[str] = None,
    suggest_top: int = 5
):
    import pandas as pd
    if csv_path:
        out = suggestions_df.copy()
        out.insert(0, "site_key", site_key)
        out.insert(1, "site_name", site_name)
        out.insert(2, "site_lat", site_lat)
        out.insert(3, "site_lon", site_lon)
        header = not os.path.exists(csv_path)
        out.to_csv(csv_path, mode="a", header=header, index=False)

    if jsonl_path:
        topN = int(suggest_top)
        payload = {
            "site_key": site_key,
            "site_name": site_name,
            "site_lat": site_lat,
            "site_lon": site_lon,
            "suggest_top": topN,
            "suggestions": []
        }
        head = suggestions_df.head(topN)
        for _, row in head.iterrows():
            payload["suggestions"].append({
                "station_id": row["station_id"],
                "station_name": row.get("station_name"),
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
                "distance_km": float(row["distance_km"]),
                "hourly_pct": (None if "hourly_pct" not in row or (isinstance(row["hourly_pct"], float) and math.isnan(row["hourly_pct"])) else float(row["hourly_pct"])),
                "score": float(row["score"]),
            })
        with open(jsonl_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\n")

def maybe_prompt_pick(suggestions_df, suggest_top: int) -> Optional[str]:
    if suggestions_df.empty:
        return None
    head = suggestions_df.head(int(suggest_top)).reset_index(drop=True)
    try:
        choice = input("Choose a station [1..{0}] or press Enter to skip: ".format(len(head))).strip()
    except EOFError:
        return None
    if not choice:
        return None
    if not choice.isdigit():
        return None
    idx = int(choice) - 1
    if 0 <= idx < len(head):
        return str(head.loc[idx, "station_id"])
    return None
