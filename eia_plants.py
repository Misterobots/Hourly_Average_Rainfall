# eia_v2.py
# Minimal EIA v2 API helper to fetch Generator Operator-style name by plant_id_eia
# Usage from djf_avg_hourly.py:  from eia_v2 import get_go_by_plant

import os
import time
import requests

EIA_BASE = "https://api.eia.gov/v2"
TIMEOUT  = 60
SLEEP    = 0.15

# Preferred column names in descending order for "Generator Operator" semantics
PREFERRED_NAME_KEYS = [
    "operator_name",          # common in generator-level datasets
    "generator_operator",     # sometimes present in generator views
    "utility_name_eia",       # EIA utility responsible for the plant
    "owner_name",             # fallback if operator not present
]

def _req_json(url, params=None, timeout=TIMEOUT):
    r = requests.get(url, params=params or {}, timeout=timeout)
    r.raise_for_status()
    return r.json()

def _discover_children(api_key, route="electricity"):
    """
    Returns a list of child routes under the given route, e.g. 'electricity' → ['retail-sales', 'eia860', ...]
    """
    meta = _req_json(f"{EIA_BASE}/{route}", params={"api_key": api_key})
    routes = []
    try:
        routes = [c.get("id") for c in meta.get("routes", []) if c.get("id")]
    except Exception:
        pass
    return routes

def _fetch_metadata(api_key, route):
    """Return metadata blob for a leaf route (without /data)."""
    return _req_json(f"{EIA_BASE}/{route}", params={"api_key": api_key})

def _route_has_plant_facet(meta):
    """True if metadata shows a 'plant_id_eia' facet."""
    try:
        facets = meta.get("facets") or {}
        return any(k.lower() == "plant_id_eia" for k in facets.keys())
    except Exception:
        return False

def _extract_best_name_row(row):
    for k in PREFERRED_NAME_KEYS:
        if k in row and row[k]:
            return k, row[k]
    # Last resort: sniff any column that seems like an entity name
    for k, v in row.items():
        if v and any(tag in k.lower() for tag in ("operator", "utility_name", "owner_name", "entity_name")):
            return k, v
    return None, None

def _try_route_for_plant(api_key, route, plant_id):
    """
    Attempt to query one route with facets[plant_id_eia]=plant_id and return a best operator-style name.
    """
    # Request only a handful of columns to keep it light; routes ignore unknown columns gracefully.
    params = {
        "api_key": api_key,
        "facets[plant_id_eia][]": str(plant_id),
        "length": 5,  # small sample is enough to read a name column
        # Hint at columns that often exist across eia860 plant/generator routes:
        "data[0]": "plant_id_eia",
        "data[1]": "plant_name_eia",
        "data[2]": "operator_name",
        "data[3]": "generator_operator",
        "data[4]": "utility_id_eia",
        "data[5]": "utility_name_eia",
        "data[6]": "owner_name",
    }
    url = f"{EIA_BASE}/{route}/data/"
    try:
        js = _req_json(url, params=params)
    except requests.HTTPError as he:
        # Many routes won't accept plant facets: skip quietly
        return None
    except Exception:
        return None

    rows = (js.get("response") or {}).get("data") or []
    if not rows:
        return None

    # Prefer rows that include our plant_id exactly
    rows = [r for r in rows if str(r.get("plant_id_eia", "")) == str(plant_id)] or rows
    best_key, best_val = None, None
    for r in rows:
        k, v = _extract_best_name_row(r)
        if v:
            best_key, best_val = k, v
            break
    if best_val:
        # Also try to return plant_name if present
        plant_name = r.get("plant_name_eia") or ""
        util_id    = r.get("utility_id_eia") or ""
        return {
            "plant_id_eia": str(plant_id),
            "plant_name_eia": plant_name,
            "go_name": best_val,
            "go_name_field": best_key,
            "utility_id_eia": util_id
        }
    return None

def get_go_by_plant(plant_id, api_key=None):
    """
    High-level function: discover likely eia860 routes, pick any that accept plant facet,
    and return the best Operator-style name. Returns None if not found.
    """
    api_key = api_key or os.getenv("EIA_API_KEY", "").strip()
    if not api_key:
        return None

    # Step 1: look under /v2/electricity for an 'eia860' family of routes
    children = _discover_children(api_key, route="electricity") or []
    # Prefer obvious candidates first
    priority = [c for c in children if "eia860" in str(c).lower()] + [c for c in children if "eia" in str(c).lower()]
    seen = set()
    queue = []
    for c in priority + children:
        if c and c not in seen:
            queue.append(f"electricity/{c}")
            seen.add(c)

    # Crawl one level down for each ‘family’ node to find leaf nodes (e.g., electricity/eia860/*)
    leaf_routes = []
    for r in queue:
        try:
            kids = _discover_children(api_key, route=r)
            if kids:
                for k in kids:
                    leaf_routes.append(f"{r}/{k}")
            else:
                leaf_routes.append(r)
        except Exception:
            continue
        time.sleep(SLEEP)

    # Try each leaf route’s metadata to see if it exposes plant facet
    candidates = []
    for r in leaf_routes:
        try:
            meta = _fetch_metadata(api_key, r)
            if _route_has_plant_facet(meta):
                candidates.append(r)
        except Exception:
            pass
        time.sleep(SLEEP)

    # Try preferred guesses first to be faster:
    preferred_order = []
    for guess in ("electricity/eia860/plant", "electricity/eia860/generator",
                  "electricity/eia860/plant-status", "electricity/eia860/ownership"):
        if guess in candidates:
            preferred_order.append(guess)
    for c in candidates:
        if c not in preferred_order:
            preferred_order.append(c)

    # Query each candidate for this plant
    for route in preferred_order:
        ans = _try_route_for_plant(api_key, route, plant_id)
        if ans:
            return ans
        time.sleep(SLEEP)

    return None
