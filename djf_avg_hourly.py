#!/usr/bin/env python3
# djf_avg_hourly.py
# ECWT workbook + DJF daily×hourly climatology + NERC + EIA plant URL-only fallback
#
# New in this build:
# - Composite fallback across up to 5 nearby stations:
#   If candidate #1 is missing any required year(s), use the next closest to
#   fetch ONLY those missing years, continuing up to 5 candidates total.
#   (Logged as Stage=CompositeInfo on Errors sheet.)
# - Still caps top-N distance candidates by --max-candidates (default 5), with
#   auto-expansion to 15/30 only if none have ANY files.
# - Preflight filters out non-numeric station IDs.
# - Plant coords from EIA ZIP URL (no API); Plant_ID preferred; else fuzzy.
# - Removed tz dtype deprecation warnings.
# - Retains Yearly_Lows sheet.

import os, io, re, csv, math, time, argparse, calendar, pathlib, sys, zipfile
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import requests
from dateutil import tz
from timezonefinder import TimezoneFinder
from difflib import SequenceMatcher
from pandas import DatetimeTZDtype
from openpyxl.utils.dataframe import dataframe_to_rows


# --------------------- Tunables ----------------------
REQUESTS_TIMEOUT = 60
REQUESTS_SLEEP   = 0.12
MIN_VALID_ROWS_PER_SITE = 48
DEFAULT_MAX_CANDIDATES  = 5
COMPOSITE_TRY_LIMIT     = 5  # <= how many nearby stations we may use to fill missing year(s)

ISD_HISTORY_URL = "https://www.ncei.noaa.gov/pub/data/noaa/isd-history.csv"
ISD_CACHE_FILE  = "isd-history.csv"

tf = TimezoneFinder()
ERRORS  = []
SUGGEST = []

# simple HEAD/GET cache for existence checks
_URL_EXISTS_CACHE: dict[str, bool] = {}

def log_error(stage, site=None, lat=None, lon=None, station_id=None, station_name=None,
              year=None, url=None, http_status=None, message=None):
    ERRORS.append({
        "Stage": stage or "",
        "Site": site or "",
        "Lat": lat if lat is not None else "",
        "Lon": lon if lon is not None else "",
        "StationID": station_id or "",
        "StationName": station_name or "",
        "Year": year if year is not None else "",
        "URL": url or "",
        "HTTPStatus": http_status if http_status is not None else "",
        "ErrorMessage": message or "",
    })

def last_error_for(site, station_id):
    for e in reversed(ERRORS):
        if e.get("Site") == site and e.get("StationID") == station_id:
            return e
    return None

# ------------------------ Utils ----------------------
def ensure_dir(p):
    pathlib.Path(p).mkdir(parents=True, exist_ok=True)

def slugify(name, maxlen=31):
    s = re.sub(r'[^A-Za-z0-9]+', '_', str(name)).strip('_')
    return (s or "site")[:maxlen]

def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlmb = math.radians(float(lon2) - float(lon1))
    a = math.sin(dphi/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dlmb/2)**2
    return 2*r*math.asin(math.sqrt(a))

def c_to_f(c): return c*9/5+32

def norm_text(s):
    s = str(s).lower()
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()

def fuzzy_ratio(a, b):
    return SequenceMatcher(None, norm_text(a), norm_text(b)).ratio()

# --------------------- DJF windows -------------------
def djf_window_from_years(start_year, end_year):
    start_dt = datetime(int(start_year), 12, 1, 0, 0, 0)
    feb_last = calendar.monthrange(int(end_year)+1, 2)[1]
    end_dt   = datetime(int(end_year)+1, 2, feb_last, 23, 59, 59)
    return start_dt, end_dt

def winter_ranges(start_year, end_year):
    return [(f"{y}-{y+1}", int(y), int(y)+1) for y in range(int(start_year), int(end_year)+1)]

# --------------- sites.csv normalization --------------
def _parse_lat(val):
    if pd.isna(val): return np.nan
    s = str(val).strip().upper().replace('\u00B0','')
    if ',' in s: return np.nan
    sign = -1.0 if s.endswith('S') else 1.0
    s2 = re.sub(r'[^0-9\.\-\+]+','', s)
    try: return float(s2)*sign
    except: return np.nan

def _parse_lon(val):
    if pd.isna(val): return np.nan
    s = str(val).strip().upper().replace('\u00B0','')
    if ',' in s: return np.nan
    if re.search(r'[EW]\s*$', s):
        sign = -1.0 if s.endswith('W') else 1.0
    else:
        sign = 1.0
    s2 = re.sub(r'[^0-9\.\-\+]+','', s)
    try: return float(s2)*sign
    except: return np.nan

def _split_latlon(val):
    if pd.isna(val): return np.nan, np.nan
    s = str(val).strip().upper().replace('\u00B0','')
    s = re.sub(r'^[\(\[\{]\s*', '', s); s = re.sub(r'[\)\]\}]\s*$', '', s)
    s = s.replace(';', ','); s = re.sub(r'\s+', ' ', s)
    if ',' not in s and ' ' in s:
        parts = s.split()
        if len(parts) >= 2: s = parts[0] + ',' + parts[1]
    parts = [p.strip() for p in s.split(',') if p.strip()]
    if len(parts) < 2: return np.nan, np.nan
    return _parse_lat(parts[0]), _parse_lon(parts[1])

def load_and_normalize_sites(path):
    if not os.path.exists(path):
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Site","Lat","Lon","GO_NCR","GO_NAME","Plant_ID"])
            w.writerow(["Example Site", 29.7604, -95.3698, "", "", ""])
        print(f"Created template {path}; fill it and re-run.")
        sys.exit(0)

    raw = pd.read_csv(path, dtype=str)
    if "Site" not in raw.columns:
        raw.rename(columns={raw.columns[0]: "Site"}, inplace=True)

    df = raw.copy()

    if "Lat" in df.columns and "Lon" in df.columns:
        mask = df["Lat"].fillna("").str.contains(",", regex=False)
        if mask.any():
            latlon = df.loc[mask, "Lat"].apply(_split_latlon)
            df.loc[mask, "Lat"] = [lat for lat,_ in latlon]
            df.loc[mask, "Lon"] = [lon for _,lon in latlon]

    alt_cols = [c for c in df.columns if c.lower() in ("coord","coords","coordinate","coordinates","location","latlon","lat_lon")]
    if alt_cols:
        col = alt_cols[0]
        latlons = df[col].apply(_split_latlon)
        lat_fill = [lat for lat,_ in latlons]
        lon_fill = [lon for _,lon in latlons]
        if "Lat" not in df.columns: df["Lat"] = lat_fill
        else: df["Lat"] = df["Lat"].where(df["Lat"].notna(), lat_fill)
        if "Lon" not in df.columns: df["Lon"] = lon_fill
        else: df["Lon"] = df["Lon"].where(df["Lon"].notna(), lon_fill)

    if "Lat" not in df.columns: df["Lat"] = np.nan
    if "Lon" not in df.columns: df["Lon"] = np.nan
    df["Lat"] = pd.to_numeric(df["Lat"].apply(lambda v: _parse_lat(v) if isinstance(v,str) else v), errors="coerce")
    df["Lon"] = pd.to_numeric(df["Lon"].apply(lambda v: _parse_lon(v) if isinstance(v,str) else v), errors="coerce")

    keep = [c for c in ["Site","Lat","Lon","GO_NCR","GO_NAME","Plant_ID"] if c in df.columns]
    df = df[keep].reset_index(drop=True)
    return df

# --------------- ISD station catalog & search ---------------
def isd_history_df(cache_file=ISD_CACHE_FILE, src_url=ISD_HISTORY_URL):
    need = not os.path.exists(cache_file) or (time.time() - os.path.getmtime(cache_file) > 30*86400)
    if need:
        print(f"Downloading ISD station list: {src_url}")
        r = requests.get(src_url, timeout=REQUESTS_TIMEOUT); r.raise_for_status()
        with open(cache_file, "wb") as f: f.write(r.content)
    df = pd.read_csv(cache_file, dtype=str)
    expected = {"USAF","WBAN","STATION NAME","CTRY","STATE","ICAO","LAT","LON","BEGIN","END"}
    if not expected.issubset(df.columns):
        log_error("StationCatalogParse", message="isd-history.csv missing expected columns")
        raise RuntimeError("isd-history.csv missing expected columns")
    df["LAT"] = pd.to_numeric(df["LAT"], errors="coerce")
    df["LON"] = pd.to_numeric(df["LON"], errors="coerce")
    df = df.dropna(subset=["LAT","LON"])
    df["USAF"] = df["USAF"].astype(str).str.zfill(6)
    df["WBAN"] = df["WBAN"].astype(str).str.zfill(5)
    return df

def date_yyyymmdd(s):
    try: return datetime.strptime(str(s), "%Y%m%d")
    except: return None

def station_id_usaf_wban(usaf, wban):
    return f"{str(usaf).zfill(6)}{str(wban).zfill(5)}"

def _is_numeric_station_id(sid: str) -> bool:
    s = str(sid)
    return s.isdigit() and len(s) == 11

def candidate_stations(df_hist, site_lat, site_lon, start_dt, end_dt,
                       max_radius_km=400, force_any_distance=True, max_candidates=DEFAULT_MAX_CANDIDATES):
    df = df_hist.dropna(subset=["LAT","LON","BEGIN","END"]).copy()
    df["BEGIN_DT"] = df["BEGIN"].apply(date_yyyymmdd)
    df["END_DT"]   = df["END"].apply(date_yyyymmdd)
    df = df.dropna(subset=["BEGIN_DT","END_DT"])
    df = df[(df["END_DT"] >= start_dt) & (df["BEGIN_DT"] <= end_dt)]
    if df.empty: return []

    df["dist_km"] = df.apply(lambda r: haversine_km(site_lat, site_lon, float(r["LAT"]), float(r["LON"])), axis=1)
    base = df[df["dist_km"] <= float(max_radius_km)].sort_values("dist_km")
    if base.empty and force_any_distance:
        base = df.sort_values("dist_km")
    base = base.head(int(max_candidates))

    out = []
    for _, r in base.iterrows():
        sid = station_id_usaf_wban(r["USAF"], r["WBAN"])
        out.append({
            "USAF": r["USAF"], "WBAN": r["WBAN"],
            "StationID": sid, "Name": r["STATION NAME"],
            "Lat": float(r["LAT"]), "Lon": float(r["LON"]),
            "Begin": r["BEGIN"], "End": r["END"],
            "Distance_km": float(r["dist_km"]),
            "State": r.get("STATE","") or "", "Country": r.get("CTRY","") or ""
        })
    return out

# ---------------- NOAA global-hourly helpers -----------------
def _gh_url(station_id, year):
    return f"https://www.ncei.noaa.gov/data/global-hourly/access/{int(year)}/{station_id}.csv"

def _url_exists(url: str) -> bool:
    if url in _URL_EXISTS_CACHE:
        return _URL_EXISTS_CACHE[url]
    try:
        r = requests.head(url, timeout=REQUESTS_TIMEOUT)
        if r.status_code == 405:
            r = requests.get(url, stream=True, timeout=REQUESTS_TIMEOUT)
        ok = (r.status_code == 200)
    except Exception:
        ok = False
    _URL_EXISTS_CACHE[url] = ok
    return ok

def station_has_any_files(station_id: str, years: list[int]) -> bool:
    if not _is_numeric_station_id(station_id):
        return False
    for y in years:
        if _url_exists(_gh_url(station_id, y)):
            return True
    return False

def available_years_for_station(station_id: str, years: list[int]) -> set[int]:
    """Return subset of 'years' that exist for this station in GH archive."""
    if not _is_numeric_station_id(station_id):
        return set()
    return {y for y in years if _url_exists(_gh_url(station_id, y))}

def fetch_station_year_csv(usaf_wban, year, site=None, lat=None, lon=None, station_name=None):
    url = _gh_url(usaf_wban, year)
    print(f"FETCH {year}: {url}")
    try:
        r = requests.get(url, timeout=REQUESTS_TIMEOUT)
        if r.status_code == 404:
            log_error("Fetch404", site, lat, lon, usaf_wban, station_name, int(year), url, 404, "Station-year file not found (404)")
            print("  -> 404")
            return None
        r.raise_for_status()
    except requests.HTTPError as he:
        body = ""
        try: body = r.text[:500]
        except: pass
        log_error("FetchHTTPError", site, lat, lon, usaf_wban, station_name, int(year), url, getattr(r,"status_code",""), f"{he} | body: {body}")
        return None
    except Exception as e:
        log_error("FetchError", site, lat, lon, usaf_wban, station_name, int(year), url, None, str(e))
        return None

    try:
        df = pd.read_csv(io.BytesIO(r.content), dtype=str)
        return df
    except Exception as e:
        log_error("CSVParseError", site, lat, lon, usaf_wban, station_name, int(year), url, None, str(e))
        return None

def parse_tmp_value(tmp_str):
    if pd.isna(tmp_str): return np.nan
    s = str(tmp_str).strip()
    if not s: return np.nan
    raw = (s.split(",")[0] if "," in s else s).strip()
    if raw in ("", "9999", "+9999", "-9999"): return np.nan
    try: return int(raw) / 10.0
    except:
        try: return float(raw)
        except: return np.nan

# ------------------- Hourly (DST-safe) -----------------------
def resample_to_hourly_local(df_all, tzinfo, mode="interpolate", fill="linear", interp_limit=3):
    if df_all.empty:
        return pd.DataFrame(columns=["DATE","DATE_LOCAL","TMP_C","RawObs","IsFilled"])

    df = df_all.copy()
    if not isinstance(df["DATE"].dtype, DatetimeTZDtype):
        df["DATE"] = pd.to_datetime(df["DATE"], utc=True, errors="coerce")

    df["DATE_UTC_H"] = df["DATE"].dt.floor("h")
    raw_counts = df.groupby("DATE_UTC_H")["TMP_C"].count().rename("RawObs").astype(int)
    hourly_native = df.groupby("DATE_UTC_H")["TMP_C"].mean().rename("TMP_C")

    if hourly_native.empty:
        return pd.DataFrame(columns=["DATE","DATE_LOCAL","TMP_C","RawObs","IsFilled"])

    idx_full_utc = pd.date_range(hourly_native.index.min(),
                                 hourly_native.index.max(),
                                 freq="h", tz="UTC")

    ts  = hourly_native.reindex(idx_full_utc)
    raw = raw_counts.reindex(idx_full_utc).fillna(0).astype(int)

    if mode == "interpolate":
        if fill == "linear":
            ts_filled = ts.interpolate(method="time", limit=int(interp_limit), limit_direction="both")
        elif fill == "ffill":
            ts_filled = ts.ffill(limit=int(interp_limit))
        elif fill == "bfill":
            ts_filled = ts.bfill(limit=int(interp_limit))
        else:
            ts_filled = ts
    else:
        ts_filled = ts

    is_filled = (raw == 0) & ts_filled.notna()

    out = pd.DataFrame({
        "DATE": idx_full_utc,
        "TMP_C": ts_filled.values,
        "RawObs": raw.values,
        "IsFilled": is_filled.values
    })
    out["DATE_LOCAL"] = out["DATE"].dt.tz_convert(tzinfo)
    return out

# ------------- DJF matrices + tidy (local) -------------------
def build_matrices_and_long(df_hourly_local, site_name, tz_name, djf_start, djf_end):
    if df_hourly_local.empty: return {}, pd.DataFrame()

    tzinfo = df_hourly_local["DATE_LOCAL"].dt.tz
    mask_range = (
        (df_hourly_local["DATE_LOCAL"] >= pd.Timestamp(djf_start, tz=tzinfo)) &
        (df_hourly_local["DATE_LOCAL"] <= pd.Timestamp(djf_end,   tz=tzinfo))
    )
    df = df_hourly_local.loc[mask_range].copy()
    if df.empty: return {}, pd.DataFrame()

    df["Month"] = df["DATE_LOCAL"].dt.month
    df["Day"]   = df["DATE_LOCAL"].dt.day
    df["Hour"]  = df["DATE_LOCAL"].dt.hour

    g = (df.groupby(["Month","Day","Hour"], as_index=False)
           .agg(MeanTemp_C=("TMP_C", "mean"),
                SampleCount=("RawObs", "sum"),
                FilledHours=("IsFilled", "sum")))
    g["MeanTemp_F"] = g["MeanTemp_C"].apply(c_to_f)

    pivots = {}
    for m, max_day in [(12,31),(1,31),(2,29)]:
        gg = g[g["Month"] == m].copy()
        if gg.empty:
            pivots[m] = (pd.DataFrame(), pd.DataFrame()); continue
        days  = pd.Index(range(1, max_day+1), name="Day")
        hours = pd.Index(range(24), name="Hour")
        matC = gg.pivot(index="Day", columns="Hour", values="MeanTemp_C").reindex(index=days, columns=hours)
        matF = gg.pivot(index="Day", columns="Hour", values="MeanTemp_F").reindex(index=days, columns=hours)
        matC.columns = [f"Hour{h:02d}" for h in matC.columns]
        matF.columns = [f"Hour{h:02d}" for h in matF.columns]
        pivots[m] = (matC, matF)

    g.insert(0, "Site", site_name)
    g.insert(1, "Timezone", tz_name)
    return pivots, g

# -------- Full-year minima (calendar year) -------------------
def compute_yearly_coldest_c(all_df_utc, tzinfo, start_year, end_year):
    if all_df_utc.empty:
        return pd.DataFrame(columns=["Year","MinTemp_C","MinTemp_F"])
    df = all_df_utc.copy()
    if not isinstance(df["DATE"].dtype, DatetimeTZDtype):
        df["DATE"] = pd.to_datetime(df["DATE"], utc=True, errors="coerce")
    df["DATE_LOCAL"] = df["DATE"].dt.tz_convert(tzinfo)
    df["Year"] = df["DATE_LOCAL"].dt.year.astype(int)
    df = df[(df["Year"] >= int(start_year)) & (df["Year"] <= int(end_year))]
    if df.empty:
        return pd.DataFrame(columns=["Year","MinTemp_C","MinTemp_F"])

    out = (df.groupby("Year", as_index=False)["TMP_C"].min()
             .rename(columns={"TMP_C":"MinTemp_C"}))
    out["MinTemp_F"] = out["MinTemp_C"].apply(c_to_f)
    return out

# -------------- Composite per-site over multiple stations ----
def compute_site_outputs_composite(site_name, site_lat, site_lon, candidates, needed_years,
                                   djf_start, djf_end, start_year, end_year,
                                   hourly_mode, fill_missing, interp_limit,
                                   min_hourly_cov, per_site_try_limit=COMPOSITE_TRY_LIMIT):
    """Attempt to cover all needed_years by pulling from up to N candidates (nearest first)."""
    tz_name = tf.timezone_at(lat=site_lat, lng=site_lon) or "UTC"
    st_tz = tz.gettz(tz_name)

    missing = set(needed_years)
    frames = []
    year_to_station = {}
    primary_station = None

    use_list = list(candidates)[:int(per_site_try_limit)]

    for idx, st in enumerate(use_list, start=1):
        print(f"Trying candidate {idx}/{len(use_list)}: {st['StationID']} | {st['Name']} | {st['Distance_km']:.1f} km")
        # fetch only the years still missing
        possible = available_years_for_station(st["StationID"], sorted(missing))
        for y in sorted(possible):
            df_y = fetch_station_year_csv(st["StationID"], y, site=site_name, lat=site_lat, lon=site_lon, station_name=st["Name"])
            if df_y is None:
                continue
            if "DATE" in df_y.columns and "TMP" in df_y.columns:
                df_y["DATE"]  = pd.to_datetime(df_y["DATE"], utc=True, errors="coerce")
                df_y["TMP_C"] = df_y["TMP"].apply(parse_tmp_value)
                df_y = df_y.dropna(subset=["DATE","TMP_C"])
                if not df_y.empty:
                    frames.append(df_y[["DATE","TMP_C"]])
                    year_to_station[y] = (st["StationID"], st["Name"], st["Distance_km"])
                    if primary_station is None:
                        primary_station = st
                    if y in missing:
                        missing.remove(y)
            time.sleep(REQUESTS_SLEEP)

        if not missing:
            break
        time.sleep(REQUESTS_SLEEP)

    if missing:
        # We didn't fully cover; proceed with what we have (if any), but log it.
        log_error("CompositeInfo", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", f"Missing years not available even after {len(use_list)} candidates: {sorted(missing)}")

    if not frames:
        log_error("NoDJFRows", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", "No usable station-year files across composite candidates")
        return None, None, None  # no chosen row

    # transparency: record mapping of years to stations used
    mapping = "; ".join([f"{y}:{info[0]}" for y, info in sorted(year_to_station.items())])
    if mapping:
        log_error("CompositeInfo", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", f"Years by station -> {mapping}")

    all_df = pd.concat(frames, ignore_index=True).dropna(subset=["DATE","TMP_C"])
    if all_df.empty:
        log_error("NoDJFRows", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", "All frames empty after concat (composite)")
        return None, None, None

    hourly_df = resample_to_hourly_local(all_df, st_tz, mode=hourly_mode, fill=fill_missing, interp_limit=interp_limit)
    if hourly_df.empty:
        log_error("ResampleEmpty", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", "Resample produced empty frame (composite)")
        return None, None, None

    djf_start_utc = pd.Timestamp(djf_start, tz="UTC")
    djf_end_utc   = pd.Timestamp(djf_end,   tz="UTC")
    mask = (hourly_df["DATE"] >= djf_start_utc) & (hourly_df["DATE"] <= djf_end_utc)
    df_win = hourly_df.loc[mask].copy()
    if df_win.empty:
        log_error("CoverageCheck", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", "No DJF hours after resample (composite)")
        return None, None, None

    hourly_cov = (df_win["RawObs"] > 0).mean()
    if min_hourly_cov and hourly_cov < float(min_hourly_cov):
        log_error("CoverageFail", site_name, site_lat, site_lon,
                  (primary_station or {}).get("StationID") if primary_station else "",
                  (primary_station or {}).get("Name") if primary_station else "",
                  None, "", "", f"Hourly coverage {hourly_cov:.3f} < min {min_hourly_cov}")
        return None, None, None

    pivots, tidy = build_matrices_and_long(df_win, site_name, tz_name, djf_start, djf_end)
    if tidy.empty or tidy["SampleCount"].sum() < MIN_VALID_ROWS_PER_SITE:
        log_error(
            "InsufficientSamples",
            site_name, site_lat, site_lon,
            (primary_station or {}).get("StationID") if primary_station else "",
            (primary_station or {}).get("Name") if primary_station else "",
            None, "", "",
            f"Samples={int(tidy['SampleCount'].sum()) if not tidy.empty else 0} < min {MIN_VALID_ROWS_PER_SITE}",
        )
        return None, None, None

    # --- NEW: build a Clean-and-Filter style table and compute ECWT from MEASURED data only ---
    # df_win is the DJF subset of the hourly-local dataframe with RawObs and IsFilled.
    # Per EOP-012 ECWT definition and NERC 'Calculating ECWT' workbook, ECWT is based on
    # the hourly temperatures actually measured in December, January, and February. :contentReference[oaicite:12]{index=12}
    df_clean = df_win.loc[df_win["RawObs"] > 0, ["DATE_LOCAL", "TMP_C"]].copy()
    if df_clean.empty:
        # Fall back to whatever we have in df_win, but still document via error log.
        log_error(
            "NoMeasuredDataForECWT",
            site_name, site_lat, site_lon,
            (primary_station or {}).get("StationID") if primary_station else "",
            (primary_station or {}).get("Name") if primary_station else "",
            None, "", "",
            "All DJF hours have RawObs <= 0; ECWT fallback uses df_win['TMP_C']."
        )
        df_clean = df_win[["DATE_LOCAL", "TMP_C"]].copy()

    df_clean["TMP_F"] = df_clean["TMP_C"].apply(c_to_f)

    # ECWT calculation strictly from measured temperatures (no interpolated values).
    tmp_f = df_clean["TMP_F"].dropna()
    ecwt_f = float(np.nanpercentile(tmp_f.values, 0.2, method="linear")) if not tmp_f.empty else np.nan

    # Yearly coldest temps (for extra context / adequacy evidence).
    yearly_coldest = compute_yearly_coldest_c(all_df, st_tz, start_year, end_year)


    # chosen row: nearest station that actually contributed data (primary_station)
    chosen_row = None
    if primary_station:
        chosen_row = {
            "StationID": primary_station["StationID"],
            "StationName": primary_station["Name"],
            "StationLat": primary_station["Lat"],
            "StationLon": primary_station["Lon"],
            "Distance_km": round(primary_station["Distance_km"], 3),
            "StationBegin": primary_station["Begin"],
            "StationEnd": primary_station["End"],
            "State": primary_station.get("State",""),
            "Country": primary_station.get("Country","")
        }

        result = {
        "tz": tz_name,
        "pivots": pivots,
        "tidy": tidy,
        "ecwt_f": ecwt_f,
        "yearly_coldest": yearly_coldest,
        # NEW: Clean-and-Filter style data for this site (DJF, measured hours only)
        "ecwt_clean": df_clean,
    }
    return result, chosen_row, year_to_station


# ------------------- NERC helpers ----------------------------
def load_nerc_registry(path_or_url=""):
    path = ""
    if path_or_url.startswith("http"):
        try:
            r = requests.get(path_or_url, timeout=REQUESTS_TIMEOUT); r.raise_for_status()
            path = os.path.join("data","reference","NERC_Compliance_Registry_Matrix.xlsx")
            ensure_dir(os.path.dirname(path))
            with open(path, "wb") as f: f.write(r.content)
        except Exception as e:
            log_error("DataDownload", message=f"NERC matrix download failed: {e}")
            return pd.DataFrame(columns=["EntityName","NCR","EntityType"])
    else:
        path = path_or_url

    if not path or not os.path.exists(path):
        try:
            url = "https://www.nerc.com/pa/comp/Registration%20and%20Certification%20DL/NERC_Compliance_Registry_Matrix_Excel.xlsx"
            r = requests.get(url, timeout=REQUESTS_TIMEOUT); r.raise_for_status()
            path = os.path.join("data","reference","NERC_Compliance_Registry_Matrix.xlsx")
            ensure_dir(os.path.dirname(path))
            with open(path, "wb") as f: f.write(r.content)
            print("[NERC] Downloaded current Compliance Registry Matrix.")
        except Exception as e:
            log_error("DataDownload", message=f"Default NERC matrix download failed: {e}")
            return pd.DataFrame(columns=["EntityName","NCR","EntityType"])

    xls = pd.ExcelFile(path)
    use_sheet = None
    for s in xls.sheet_names:
        if "matrix" in s.lower() or "registry" in s.lower() or "entities" in s.lower():
            use_sheet = s; break
    use_sheet = use_sheet or xls.sheet_names[0]

    df = pd.read_excel(path, sheet_name=use_sheet, dtype=str)

    def pick(*keys):
        for want in keys:
            for c in df.columns:
                if norm_text(c) == norm_text(want): return c
        for c in df.columns:
            if any(want.lower() in c.lower() for want in keys): return c
        return None

    c_name = pick("Entity Name","Registered Entity Name","Entity")
    c_ncr  = pick("NCR", "NCR ID", "NCR Number", "NCR #")
    c_type = pick("Function", "Entity Type", "Registration", "Registered Function")
    if not c_name or not c_ncr:
        log_error("NERC_Parse", message="Missing expected columns in NERC matrix")
        return pd.DataFrame(columns=["EntityName","NCR","EntityType"])

    out = pd.DataFrame({
        "EntityName": df[c_name].astype(str),
        "NCR": df[c_ncr].astype(str),
        "EntityType": df[c_type].astype(str) if c_type else ""
    }).dropna(subset=["EntityName","NCR"]).reset_index(drop=True)

    if "EntityType" in out.columns and out["EntityType"].notna().any():
        m = out["EntityType"].str.contains("GO", case=False, na=False)
        out = out[m] if m.any() else out
    return out

def build_go_suggestions(site_name, nerc_df, topn=3, state_hint=""):
    if nerc_df is None or nerc_df.empty: return []
    scores = nerc_df["EntityName"].apply(lambda n: fuzzy_ratio(site_name, n))
    df = nerc_df.copy()
    df["Score"] = scores
    df = df.sort_values("Score", ascending=False).head(topn)
    out = []
    for _, r in df.iterrows():
        out.append({"Site": site_name, "Suggest_GO_Name": r["EntityName"], "Suggest_GO_NCR": r["NCR"], "Score": round(float(r["Score"]), 4)})
    return out

def augment_sites_go_fields(sites_df, nerc_df, suggest_top=3):
    df = sites_df.copy()
    for i, row in df.iterrows():
        site = str(row["Site"])
        have_go  = bool(str(row.get("GO_NAME","") or "").strip())
        have_ncr = bool(str(row.get("GO_NCR","") or "").strip())
        if have_go and have_ncr: continue
        suggs = build_go_suggestions(site, nerc_df, topn=int(suggest_top))
        SUGGEST.extend(suggs)
        if suggs:
            best = suggs[0]
            if not have_go:  df.at[i, "GO_NAME"] = best["Suggest_GO_Name"]
            if not have_ncr: df.at[i, "GO_NCR"]  = best["Suggest_GO_NCR"]
    return df

# ------------------ EIA Plant fallback (URL only) ------------
def _zip_is_valid_bytes(b: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(b)) as zf:
            zf.testzip()
        return True
    except Exception:
        return False

def _read_eia_plant_sheet_from_zipbytes(b: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(b)) as zf:
        names = zf.namelist()
        cand = None
        for n in names:
            if re.search(r'(?i)2[_\s-]*1[_\s-]*plant.*\.(xlsx|xls)$', n):
                cand = n; break
        if not cand:
            for n in names:
                if re.search(r'(?i)plant.*\.(xlsx|xls)$', n):
                    cand = n; break
        if not cand:
            raise RuntimeError("Plant sheet not found in EIA zip")

        with zf.open(cand) as f:
            data = f.read()

    try:
        tmp = pd.read_excel(io.BytesIO(data), sheet_name=0, header=None, dtype=str)
        header_row = None
        for i in range(min(15, len(tmp))):
            rowvals = [str(x).strip().lower() for x in tmp.iloc[i].tolist()]
            if any("plant code" in v for v in rowvals) and any("plant name" in v for v in rowvals):
                header_row = i; break
        if header_row is None: header_row = 0
        df = pd.read_excel(io.BytesIO(data), sheet_name=0, header=header_row, dtype=str)
    except Exception:
        df = pd.read_excel(io.BytesIO(data), sheet_name=0, dtype=str)

    def pick_col(df, *cands):
        for want in cands:
            for c in df.columns:
                if norm_text(c) == norm_text(want): return c
        for c in df.columns:
            if any(w in c.lower() for w in [w.lower() for w in cands]): return c
        return None

    c_code = pick_col(df, "Plant Code","PlantCode","Plant ID","PlantID")
    c_name = pick_col(df, "Plant Name","PlantName")
    c_lat  = pick_col(df, "Latitude","Latitude (decimal)")
    c_lon  = pick_col(df, "Longitude","Longitude (decimal)")
    if not c_code or not c_name or not c_lat or not c_lon:
        raise RuntimeError("Expected Plant columns not found in EIA Plant sheet")

    out = pd.DataFrame({
        "PlantCode": pd.to_numeric(df[c_code], errors="coerce").astype("Int64"),
        "PlantName": df[c_name].astype(str),
        "Lat": pd.to_numeric(df[c_lat], errors="coerce"),
        "Lon": pd.to_numeric(df[c_lon], errors="coerce")
    })
    out = out.dropna(subset=["PlantCode","Lat","Lon"]).reset_index(drop=True)
    return out

def load_eia_plants_from_url(eia_plant_url:str) -> pd.DataFrame:
    if not eia_plant_url:
        print("[EIA] No --eia-plant-url provided. Skipping EIA coordinate fallback.")
        return pd.DataFrame(columns=["PlantCode","PlantName","Lat","Lon"])
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; AENA-ECWT/1.0)"}
        r = requests.get(eia_plant_url, timeout=REQUESTS_TIMEOUT, headers=headers)
        r.raise_for_status()
        if not _zip_is_valid_bytes(r.content):
            snippet = r.content[:200].decode("latin1", errors="ignore")
            log_error("EIA_ZipInvalid", url=eia_plant_url, message=f"Not a valid ZIP. Head {r.headers.get('Content-Type','?')} Snippet: {snippet[:120]}")
            print("[EIA] Provided URL did not return a valid ZIP. See Errors sheet for details.")
            return pd.DataFrame(columns=["PlantCode","PlantName","Lat","Lon"])
        print(f"[EIA] Loaded plant sheet from URL -> {eia_plant_url}")
        return _read_eia_plant_sheet_from_zipbytes(r.content)
    except Exception as e:
        log_error("EIA_Download", url=eia_plant_url, message=str(e))
        print(f"[EIA] Download failed: {e}")
        return pd.DataFrame(columns=["PlantCode","PlantName","Lat","Lon"])

def fill_coords_from_eia(sites_df: pd.DataFrame, eia_plants: pd.DataFrame, verbose=True) -> pd.DataFrame:
    if eia_plants is None or eia_plants.empty:
        return sites_df
    df = sites_df.copy()
    for i, row in df.iterrows():
        lat_ok = pd.notna(row.get("Lat"))
        lon_ok = pd.notna(row.get("Lon"))
        if lat_ok and lon_ok:
            continue

        site = str(row["Site"])
        go_name = str(row.get("GO_NAME","") or "")
        plant_id = row.get("Plant_ID", "")
        used = False

        # Prefer Plant_ID exact match
        if plant_id and str(plant_id).strip():
            try:
                pid = int(str(plant_id).strip())
                m = eia_plants[eia_plants["PlantCode"] == pid]
                if not m.empty:
                    df.at[i, "Lat"] = float(m.iloc[0]["Lat"])
                    df.at[i, "Lon"] = float(m.iloc[0]["Lon"])
                    used = True
                    if verbose:
                        print(f"[EIA] {site}: set coords by Plant_ID={pid} -> ({df.at[i,'Lat']}, {df.at[i,'Lon']})")
            except Exception:
                pass

        # Otherwise fuzzy match PlantName to Site OR GO_NAME (best score wins)
        if not used:
            def best_match(name):
                if not name: return None, 0.0
                eia_plants["__score"] = eia_plants["PlantName"].apply(lambda n: fuzzy_ratio(name, n))
                top = eia_plants.sort_values("__score", ascending=False).head(1)
                if top.empty: return None, 0.0
                return top.iloc[0], float(top.iloc[0]["__score"])

            top_site, score_site = best_match(site)
            top_go,   score_go   = best_match(go_name)

            top = None; score = 0.0
            if score_site >= score_go:
                top, score = top_site, score_site
            else:
                top, score = top_go, score_go

            if top is not None and score >= 0.90:
                df.at[i, "Lat"] = float(top["Lat"])
                df.at[i, "Lon"] = float(top["Lon"])
                used = True
                if verbose:
                    src = "GO_NAME" if score_go > score_site else "Site"
                    print(f"[EIA] {site}: set coords by fuzzy {src}→'{top['PlantName']}' (score {score:.2f}) -> ({df.at[i,'Lat']}, {df.at[i,'Lon']})")

        if not used and verbose:
            print(f"[EIA] {site}: no Plant_ID/fuzzy match found for coordinates.")

    return df

# ------------------ Workbook writer --------------------------
def to_excel_safe(df):
    if df is None or df.empty: return df
    out = df.copy()
    for col in out.columns:
        if isinstance(out[col].dtype, DatetimeTZDtype):
            out[col] = out[col].dt.tz_convert("UTC").dt.strftime("%Y-%m-%d %H:%M:%S%z")
    return out

def make_sheet_name(site_name: str, suffix: str = "", max_len: int = 31) -> str:
    """
    Build an Excel-safe sheet name derived from a site name plus a suffix.

    - Uses slugify() to strip invalid chars.
    - Ensures total length <= 31 characters.
    - If suffix alone would exceed 31 chars, it is trimmed.
    """
    base = slugify(site_name)  # existing helper, already strips invalid chars

    # Ensure suffix fits
    if len(suffix) > max_len:
        suffix = suffix[:max_len]

    # How many chars are left for base?
    max_base_len = max_len - len(suffix)
    if max_base_len <= 0:
        base = ""
    else:
        base = base[:max_base_len]

    name = f"{base}{suffix}" if base or suffix else "Sheet"

    # Final guard – never longer than max_len
    return name[:max_len]


def write_workbook(excel_path, excel_mode, units, chosen_rows, site_results,
                   start_year, end_year, djf_start, djf_end, sites_df):
    stations_df = pd.DataFrame(chosen_rows) if chosen_rows else pd.DataFrame(
        columns=["Site","Lat","Lon","StationID","StationName","StationLat","StationLon","Distance_km","StationBegin","StationEnd","State","Country"]
    )
    errors_df = pd.DataFrame(ERRORS) if ERRORS else pd.DataFrame(
        columns=["Stage","Site","Lat","Lon","StationID","StationName","Year","URL","HTTPStatus","ErrorMessage"]
    )
    suggestions_df = pd.DataFrame(SUGGEST) if SUGGEST else pd.DataFrame(
        columns=["Site","Suggest_GO_Name","Suggest_GO_NCR","Score"]
    )
    info_df = pd.DataFrame([
        {"Parameter": "Years Start", "Value": int(start_year)},
        {"Parameter": "Years End",   "Value": int(end_year)},
        {"Parameter": "DJF Start (UTC filter)", "Value": djf_start.isoformat()},
        {"Parameter": "DJF End (UTC filter)",   "Value": djf_end.isoformat()},
        {"Parameter": "Excel Mode",  "Value": excel_mode},
        {"Parameter": "Units",       "Value": units}
    ])

    tidies = []
    yearly = []
    for sr in (site_results or []):
        if sr and "tidy" in sr and sr["tidy"] is not None and not sr["tidy"].empty:
            t = sr["tidy"].copy()
            t["MonthName"] = t["Month"].map({12:"Dec",1:"Jan",2:"Feb"})
            for c in list(t.columns):
                if isinstance(t[c].dtype, DatetimeTZDtype):
                    t[c] = t[c].dt.tz_convert("UTC").dt.strftime("%Y-%m-%d %H:%M:%S%z")
            tidies.append(t[["Site","Timezone","Month","MonthName","Day","Hour","MeanTemp_C","MeanTemp_F","SampleCount","FilledHours"]])

        if sr and "yearly_coldest" in sr and sr["yearly_coldest"] is not None and not sr["yearly_coldest"].empty:
            y = sr["yearly_coldest"].copy()
            sitename = sr["tidy"]["Site"].iloc[0] if sr.get("tidy") is not None and not sr["tidy"].empty else ""
            tzname = sr.get("tz","")
            y.insert(0, "Site", sitename)
            y.insert(1, "Timezone", tzname)
            yearly.append(y[["Site","Timezone","Year","MinTemp_C","MinTemp_F"]])

    all_tidy   = pd.concat(tidies, ignore_index=True) if tidies else pd.DataFrame(
        columns=["Site","Timezone","Month","MonthName","Day","Hour","MeanTemp_C","MeanTemp_F","SampleCount","FilledHours"]
    )
    all_yearly = pd.concat(yearly, ignore_index=True) if yearly else pd.DataFrame(
        columns=["Site","Timezone","Year","MinTemp_C","MinTemp_F"]
    )

    def grids_from_results(unit="F"):
        grids = []
        for sr in (site_results or []):
            if not sr or "tidy" not in sr or sr["tidy"].empty: continue
            site_name = sr["tidy"]["Site"].iloc[0]; piv = sr.get("pivots", {})
            for m, mon_name, max_day in [(12,"Dec",31),(1,"Jan",31),(2,"Feb",29)]:
                if m not in piv: continue
                matC, matF = piv[m]; mat = matF if unit == "F" else matC
                if mat is None or mat.empty: continue
                df = mat.copy(); df["Site"] = site_name; df["Month"] = mon_name; df["Day"] = df.index
                cols = ["Site","Month","Day"] + [c for c in df.columns if c.startswith("Hour")]
                grids.append(df[cols])
        return pd.concat(grids, ignore_index=True) if grids else pd.DataFrame(
            columns=["Site","Month","Day"]+[f"Hour{h:02d}" for h in range(24)]
        )
    grid_f = grids_from_results("F") if units in ("F","both") else None
    grid_c = grids_from_results("C") if units in ("C","both") else None

    form_rows = []
    res_map = {}
    for sr in (site_results or []):
        if sr and "tidy" in sr and not sr["tidy"].empty:
            res_map[sr["tidy"]["Site"].iloc[0]] = sr

    chosen_map = {c["Site"]: c for c in (stations_df.to_dict("records") if not stations_df.empty else [])}
    today = datetime.now().strftime("%Y-%m-%d")

    FORM_COLUMNS = [
        "GO_NCR","GO_NAME","Plant_ID",
        "Lat","Lon",
        "ECWT_F","ECWT_CalcDate",
        "StationID","StationName","StationLat","StationLon","StationDistance_km","StationBegin","StationEnd",
        "Site"
    ]

    for _, srow in sites_df.iterrows():
        site = str(srow["Site"])
        ch   = chosen_map.get(site)
        sr   = res_map.get(site)
        rec = {k: "" for k in FORM_COLUMNS}
        for k in ["GO_NCR","GO_NAME","Plant_ID","Lat","Lon"]:
            if k in srow.index and pd.notna(srow[k]):
                rec[k] = srow[k]
        if ch:
            rec["StationID"] = ch.get("StationID","")
            rec["StationName"] = ch.get("StationName","")
            rec["StationLat"] = ch.get("StationLat","")
            rec["StationLon"] = ch.get("StationLon","")
            rec["StationDistance_km"] = ch.get("StationDistance_km","")
            rec["StationBegin"] = ch.get("StationBegin","")
            rec["StationEnd"]   = ch.get("StationEnd","")
        rec["Site"] = site
        if sr and (sr.get("ecwt_f") is not None) and (not np.isnan(sr.get("ecwt_f"))):
            rec["ECWT_F"] = round(float(sr["ecwt_f"]), 2)
            rec["ECWT_CalcDate"] = today
        form_rows.append(rec)
    form_df = pd.DataFrame(form_rows, columns=FORM_COLUMNS)

    with pd.ExcelWriter(excel_path, engine="openpyxl") as xw:
        # Core sheets (unchanged)
        to_excel_safe(info_df).to_excel(xw, sheet_name="Info", index=False)
        to_excel_safe(stations_df).to_excel(xw, sheet_name="Stations", index=False)
        to_excel_safe(errors_df).to_excel(xw, sheet_name="Errors", index=False)
        to_excel_safe(all_tidy).to_excel(xw, sheet_name="DJF_Long", index=False)
        if grid_f is not None:
            to_excel_safe(grid_f).to_excel(xw, sheet_name="DJF_Grid_F", index=False)
        if grid_c is not None:
            to_excel_safe(grid_c).to_excel(xw, sheet_name="DJF_Grid_C", index=False)
        to_excel_safe(form_df).to_excel(xw, sheet_name="Form", index=False)
        to_excel_safe(suggestions_df).to_excel(xw, sheet_name="Suggestions", index=False)
        to_excel_safe(all_yearly).to_excel(xw, sheet_name="Yearly_Lows", index=False)

        # --- NEW: per-site Clean-and-Filter and ECWT worksheets, per NERC Excel examples ---
        # We need the underlying openpyxl workbook to add additional sheets with formulas.
        book = xw.book
        used_sheet_names = set(book.sheetnames)

        def make_sheet_name(site_name: str, suffix: str) -> str:
            """
            Build a safe Excel sheet name using slugify(site) plus a suffix,
            ensuring we stay within the 31-character limit and avoid duplicates.
            """
            # leave room for suffix
            base = slugify(site_name, maxlen=31 - len(suffix))
            if not base:
                base = "Site"
            name = f"{base}{suffix}"
            i = 1
            while name in used_sheet_names:
                name = f"{base}_{i}{suffix}"
                i += 1
            used_sheet_names.add(name)
            return name

        for sr in (site_results or []):
            if not sr:
                continue
            tidy_df = sr.get("tidy")
            clean_df = sr.get("ecwt_clean")
            if tidy_df is None or tidy_df.empty or clean_df is None or clean_df.empty:
                continue

            site = str(tidy_df["Site"].iloc[0])
            tz_name = sr.get("tz", "UTC")

            cf = clean_df.copy()

            # Make sure DATE is timezone-naive local datetime for Excel.
            if isinstance(cf["DATE_LOCAL"].dtype, DatetimeTZDtype):
                cf["DATE"] = (
                    cf["DATE_LOCAL"]
                    .dt.tz_convert(tz_name)
                    .dt.tz_localize(None)
                )
            else:
                cf["DATE"] = pd.to_datetime(cf["DATE_LOCAL"], errors="coerce")

            cf["HourlyDryBulbTemperature"] = cf["TMP_F"]

            cf_out = cf[["DATE", "HourlyDryBulbTemperature"]].copy()

            # Sheet names like "<Site>_CleanAndFilter" and "<Site>_ECWT", truncated safely.
            clean_name = make_sheet_name(site, "_CleanAndFilter")
            ecwt_name = make_sheet_name(site, "_ECWT")

            ws_clean = book.create_sheet(clean_name)
            ws_ecwt  = book.create_sheet(ecwt_name)


            # CLEAN AND FILTER sheet
            ws_clean = book.create_sheet(clean_name)
            for row in dataframe_to_rows(cf_out, index=False, header=True):
                ws_clean.append(row)

            # ECWT sheet: copy the same data and add the percentile formula per NERC example:
            #   =PERCENTILE.INC(B:B,0.002)
            # where column B is HourlyDryBulbTemperature. :contentReference[oaicite:14]{index=14}
            ws_ecwt = book.create_sheet(ecwt_name)
            for row in dataframe_to_rows(cf_out, index=False, header=True):
                ws_ecwt.append(row)

            # Put the ECWT formula in D1 and label C1 so the value is explicit.
            ws_ecwt["C1"] = "ECWT_F"
            ws_ecwt["D1"] = "=PERCENTILE.INC(B:B,0.002)"

# ----------------------------- CLI ---------------------------
def parse_args():
    p = argparse.ArgumentParser(description="ECWT workbook + DJF daily×hourly climatology with GO/EIA/NERC helpers.",
                                conflict_handler="resolve")
    p.add_argument("--years-start", type=int, default=2000)
    p.add_argument("--years-end",   type=int, default=2024)
    p.add_argument("--sites-csv",   type=str, default="sites.csv")
    p.add_argument("--site-name", type=str, default="", help="Manual single-site: site name (if no --sites-csv is provided)")
    p.add_argument("--site-lat", type=float, default=None, help="Manual single-site: latitude in decimal degrees")
    p.add_argument("--site-lon", type=float, default=None, help="Manual single-site: longitude in decimal degrees")
    p.add_argument("--site-plant-id", type=str, default="", help="Manual single-site: EIA Plant ID or internal plant ID")

    p.add_argument("--excel-out",   type=str, default="ECWT_Submission.xlsx")
    p.add_argument("--excel-mode",  choices=["tabs","single","form"], default="form")
    p.add_argument("--units",       choices=["F","C","both"], default="both")

    p.add_argument("--hourly-mode", choices=["interpolate","native"], default="interpolate")
    p.add_argument("--fill-missing", choices=["linear","ffill","bfill","none"], default="linear")
    p.add_argument("--interp-limit-hours", type=int, default=3)
    p.add_argument("--min-hourly-coverage", type=float, default=0.0)

    p.add_argument("--max-search-radius-km", type=float, default=400.0)
    p.add_argument("--force-any-distance", action="store_true", default=True)
    p.add_argument("--max-candidates", type=int, default=DEFAULT_MAX_CANDIDATES)
    p.add_argument("--suggest-top", type=int, default=3)

    p.add_argument("--nerc-matrix-path", type=str, default="")
    p.add_argument("--nerc-matrix-url",  type=str, default="")

    p.add_argument("--eia-plant-url", type=str, default="",
                   help="Direct URL to EIA860 ZIP containing the Plant sheet (e.g., https://www.eia.gov/electricity/data/eia860/xls/eia8602024.zip). If omitted, EIA fallback is skipped.")

    p.add_argument("--always-write", action="store_true", default=False)
    return p.parse_args()

# ------------------------------ main -------------------------
def main():
    args = parse_args()

    start_year = int(args.years_start)
    end_year   = int(args.years_end)
    if end_year < start_year:
        print("ERROR: --years-end must be >= --years-start"); sys.exit(2)

        # --- Sites input: either CSV or manual single-site fields -----------------
    if args.sites_csv:
        # Normal CSV mode
        try:
            sites = load_and_normalize_sites(args.sites_csv)
        except Exception as e:
            print(f"Error reading/normalizing {args.sites_csv}: {e}")
            log_error("SitesRead", message=str(e))
            sys.exit(1)
    else:
        # Manual mode: require name + lat + lon
        if not args.site_name or args.site_lat is None or args.site_lon is None:
            print("ERROR: Either --sites-csv must be provided, or manual site fields "
                  "(--site-name, --site-lat, --site-lon) must be specified.")
            sys.exit(2)

        # Build a sites DataFrame matching load_and_normalize_sites output columns
        sites = pd.DataFrame([{
            "Site": args.site_name,
            "Lat": args.site_lat,
            "Lon": args.site_lon,
            "GO_NCR": args.go_ncr or "",
            "GO_NAME": args.go_name or "",
            "Plant_ID": args.site_plant_id or "",
        }])


    try:
        hist = isd_history_df()
    except Exception as e:
        print(f"Error loading ISD station list: {e}")
        log_error("StationCatalog", message=str(e))
        sys.exit(1)

    nerc_df = load_nerc_registry(args.nerc_matrix_path or args.nerc_matrix_url)
    sites_aug = augment_sites_go_fields(sites, nerc_df, suggest_top=args.suggest_top)

    eia_plants = load_eia_plants_from_url(args.eia_plant_url)
    if not eia_plants.empty:
        sites_aug = fill_coords_from_eia(sites_aug, eia_plants, verbose=True)
    else:
        print("[EIA] Plant fallback disabled or unavailable; skipping coordinate fill.")

    djf_start, djf_end = djf_window_from_years(start_year, end_year)
    print(f"DJF Window: {djf_start.date()} to {djf_end.date()} (inclusive)")

    # Needed years for GH preflight (winters)
    needed_years = sorted({dec for _, dec, jf in winter_ranges(start_year, end_year)} |
                          {jf for _, dec, jf in winter_ranges(start_year, end_year)})

    chosen_rows = []
    site_results = []

    for _, row in sites_aug.iterrows():
        site = str(row["Site"])
        lat  = row.get("Lat", np.nan)
        lon  = row.get("Lon", np.nan)

        if pd.isna(lat) or pd.isna(lon):
            print(f"\n== {site} (no coordinates) ==")
            print("   -> Skipping: No Lat/Lon after EIA/NERC fallback.")
            log_error("NoCoords", site, None, None, message="No coordinates available")
            continue

        lat = float(lat); lon = float(lon)
        print(f"\n== {site} ({lat:.4f}, {lon:.4f}) ==")
        print(f"   Window: {djf_start.date()} to {djf_end.date()} (DJF only)")

        # Pull top-N; if none pass preflight ANY-year, expand
        attempt_buckets = [int(args.max_candidates), 15, 30]
        picked = []

        for bucket in attempt_buckets:
            cands = candidate_stations(
                hist, lat, lon, djf_start, djf_end,
                max_radius_km=float(args.max_search_radius_km),
                force_any_distance=bool(args.force_any_distance),
                max_candidates=bucket
            )
            if not cands:
                continue

            # Preflight: numeric ID + at least one available year
            tmp = [c for c in cands if _is_numeric_station_id(c["StationID"]) and station_has_any_files(c["StationID"], needed_years)]
            if tmp:
                picked = sorted(tmp, key=lambda r: r["Distance_km"])
                if bucket > int(args.max_candidates):
                    log_error("ExpandedCandidates", site, lat, lon, message=f"Expanded from {args.max_candidates} to {bucket} to find available GH files")
                break

        if not picked:
            print("  -> No station candidates with actual GH files (after expansion).")
            log_error("StationSearch", site, lat, lon, message="No stations with available GH files for needed years")
            continue

        # Composite attempt across up to 5 candidates (or fewer if max-candidates < 5)
        try_limit = min(COMPOSITE_TRY_LIMIT, int(args.max_candidates), len(picked))
        outputs, chosen_primary, year_map = compute_site_outputs_composite(
            site, lat, lon, picked, needed_years, djf_start, djf_end, start_year, end_year,
            args.hourly_mode, args.fill_missing, int(args.interp_limit_hours), float(args.min_hourly_coverage),
            per_site_try_limit=try_limit
        )
        if outputs:
            # chosen row for Stations sheet
            if chosen_primary:
                row_info = {
                    "Site": site, "Lat": lat, "Lon": lon,
                    **chosen_primary
                }
            else:
                # if somehow no primary was set, just record the nearest picked as placeholder
                p0 = picked[0]
                row_info = {
                    "Site": site, "Lat": lat, "Lon": lon,
                    "StationID": p0["StationID"], "StationName": p0["Name"],
                    "StationLat": p0["Lat"], "StationLon": p0["Lon"],
                    "Distance_km": round(p0["Distance_km"],3),
                    "StationBegin": p0["Begin"], "StationEnd": p0["End"],
                    "State": p0.get("State",""), "Country": p0.get("Country","")
                }
            chosen_rows.append(row_info)
            site_results.append(outputs)
        else:
            print("  -> All composite attempts failed to meet coverage/rows thresholds.")
            log_error("AllCandidatesExhausted", site, lat, lon, message="Composite across nearby stations failed")

        time.sleep(REQUESTS_SLEEP)

    if site_results or args.always_write:
        try:
            write_workbook(args.excel_out, args.excel_mode, args.units,
                           chosen_rows, site_results, start_year, end_year, djf_start, djf_end, sites_aug)
            print(f"\nWrote workbook: {args.excel_out}")
        except Exception as e:
            print(f"Failed to write workbook {args.excel_out}: {e}")
            log_error("ExcelWrite", message=str(e))
    else:
        print("No successful outputs; workbook not written (use --always-write to force).")

if __name__ == "__main__":
    main()
