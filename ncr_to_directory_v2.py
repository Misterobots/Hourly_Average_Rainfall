#!/usr/bin/env python3
# ncr_to_directory_v2.py
import argparse, pandas as pd, re
from pathlib import Path

EIA_PLANT_COLS = {
    "plant_id": ["Plant Code","Plant ID","plant_code","Plant_ID"],
    "plant_name": ["Plant Name","plant_name","Plant"],
    "lat": ["Plant Latitude","Latitude","plant_latitude","lat"],
    "lon": ["Plant Longitude","Longitude","plant_longitude","lon"],
    "state": ["State"],
    "ba": ["Balancing Authority Code","BA Code","Balancing Authority"]
}
EIA_GEN_COLS = {
    "plant_id": ["Plant Code","Plant ID","plant_code","Plant_ID"],
    "gen_id": ["Generator ID","GeneratorID","Gen ID"],
    "prime_mover": ["Prime Mover Code","Prime Mover","prime_mover"],
    "status": ["Operating Status","Status"],
    "nameplate": ["Nameplate Capacity (MW)","Nameplate Capacity","nameplate_mw"],
}
OWNER_COLS = ["Owner Name","Owner","Utility Name","owner_name","Owner Name (or Affiliate)"]
OP_COLS    = ["Operator Company Name","Operator Name","Operating Company","operator_name"]

def pick(df, opts):
    for c in df.columns:
        for o in opts:
            if str(c).strip().lower()==o.strip().lower(): return c
    low = {str(c).lower():c for c in df.columns}
    for o in opts:
        for lc,orig in low.items():
            if o.strip().lower() in lc: return orig
    return None

def norm(s):
    if pd.isna(s): return ""
    s = str(s).upper()
    s = re.sub(r"[\,\.\-/_]+"," ",s)
    s = re.sub(r"\b(LLC|INC|L\.P|LP|LTD|CO|COMPANY|CORP|CORPORATION|HOLDINGS?|SERVICES?|ENERGY|POWER|ELECTRIC|RENEWABLES?|USA|US|GLOBAL|NORTH AMERICA|NA)\b","",s)
    s = re.sub(r"\s+"," ",s).strip()
    return s

def load_registry_name(xlsx, ncr):
    if not ncr: return ""
    x = pd.ExcelFile(xlsx)
    for sh in x.sheet_names:
        df = x.parse(sh)
        ncr_col,name_col = None,None
        for c in df.columns:
            cl = str(c).lower()
            if "ncr" in cl: ncr_col = c
            if "entity" in cl and ("name" in cl or cl=="entity"): name_col = c
        if ncr_col is None: continue
        m = df[df[ncr_col].astype(str).str.upper().str.contains(ncr.upper())]
        if not m.empty:
            if name_col is None:
                name_cols = [c for c in df.columns if "name" in str(c).lower()]
                if name_cols: name_col = name_cols[0]
            return str(m.iloc[0][name_col]).strip()
    return ""

def read_eia_file(path):
    p = Path(path)
    if p.suffix.lower() in [".xlsx",".xls"]:
        x = pd.ExcelFile(p)
        # Try common tab names first
        tab_plant = next((s for s in x.sheet_names if "plant" in s.lower()), x.sheet_names[0])
        tab_gen   = next((s for s in x.sheet_names if "generator" in s.lower() or "gen" in s.lower()), x.sheet_names[min(1,len(x.sheet_names)-1)])
        pf = x.parse(tab_plant)
        gf = x.parse(tab_gen)
    else:
        raise SystemExit("Expecting XLS/XLSX for monthly 860M or extracted Plant/Generator from annual ZIP.")
    return pf, gf

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ncr", help="GO NCR (optional)")
    ap.add_argument("--go-name", help="GO Name (optional)")
    ap.add_argument("--registry-xlsx", required=False, help="NERC registry Excel to resolve GO Name from NCR")
    ap.add_argument("--eia-file", required=True, help="EIA-860M XLSX/XLS (or extracted annual Plant workbook)")
    ap.add_argument("--prime-mover", default="WT,PV", help="Comma list, e.g. WT,PV for wind/solar")
    ap.add_argument("--out-csv", required=True)
    args = ap.parse_args()

    go_name = (args.go_name or "").strip()
    if not go_name and args.ncr and args.registry_xlsx:
        go_name = load_registry_name(args.registry_xlsx, args.ncr)
    if not go_name and not args.ncr:
        raise SystemExit("Provide --go-name or --ncr + --registry-xlsx.")

    pf, gf = read_eia_file(args.eia_file)

    # Normalize owner/operator in plant file if present (helps matching)
    pf["_owner"]   = ""
    pf["_operator"]= ""
    own = next((c for c in OWNER_COLS if pick(pf,[c]) is not None), None)
    opr = next((c for c in OP_COLS    if pick(pf,[c]) is not None), None)
    if own: pf["_owner"]    = pf[pick(pf,[own])].astype(str).map(norm)
    if opr: pf["_operator"] = pf[pick(pf,[opr])].astype(str).map(norm)

    go_norm = norm(go_name) if go_name else ""
    def match_row(row):
        txt = (str(row.get("_owner","")) + " " + str(row.get("_operator",""))).strip()
        return go_norm != "" and go_norm in txt

    # Plant cols
    c_pid = pick(pf, EIA_PLANT_COLS["plant_id"]); c_pn = pick(pf,EIA_PLANT_COLS["plant_name"])
    c_lat = pick(pf, EIA_PLANT_COLS["lat"]);      c_lon= pick(pf,EIA_PLANT_COLS["lon"])
    c_st  = pick(pf, EIA_PLANT_COLS["state"]);    c_ba = pick(pf,EIA_PLANT_COLS["ba"])
    if not all([c_pid,c_pn,c_lat,c_lon]):
        raise SystemExit("Plant file missing key columns (need Plant ID/Name/Lat/Lon).")

    # Generator cols
    g_pid = pick(gf,EIA_GEN_COLS["plant_id"]); g_pmv = pick(gf,EIA_GEN_COLS["prime_mover"])
    if not g_pid or not g_pmv:
        raise SystemExit("Generator sheet missing Plant ID or Prime Mover.")

    # Filter generators by prime mover (wind/solar)
    pm_list = [s.strip().upper() for s in args.prime_mover.split(",") if s.strip()]
    gf = gf[gf[g_pmv].astype(str).str.upper().isin(pm_list)]

    # Keep only plants that have matching generators
    plant_ids = set(pd.to_numeric(gf[g_pid], errors="coerce").dropna().astype(int).tolist())
    pf["_pid_int"] = pd.to_numeric(pf[c_pid], errors="coerce").astype("Int64")
    pf2 = pf[pf["_pid_int"].isin(plant_ids)]

    # Then match to GO by owner/operator (if we resolved a GO name)
    if go_norm:
        pf2 = pf2[pf2.apply(match_row, axis=1)]

    out = pd.DataFrame({
        "GO_NCR": [args.ncr or "" for _ in range(len(pf2))],
        "GO_Name": [go_name for _ in range(len(pf2))],
        "Site": pf2[c_pn].astype(str).fillna(""),
        "Lat": pd.to_numeric(pf2[c_lat], errors="coerce"),
        "Lon": pd.to_numeric(pf2[c_lon], errors="coerce"),
        "PlantID": pf2[c_pid],
        "BA": pf2[c_ba] if c_ba else "",
        "State": pf2[c_st] if c_st else ""
    }).dropna(subset=["Lat","Lon"])
    out = out.drop_duplicates(subset=["Site","Lat","Lon"])

    Path(args.out_csv).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(args.out_csv, index=False)
    print(f"Wrote {len(out)} rows to {args.out_csv}")

if __name__ == "__main__":
    main()
