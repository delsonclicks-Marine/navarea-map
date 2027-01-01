import os
import re
import json
import math
import html
import urllib.request

# Sources to start with. Add more NAVAREA URLs to this list later.
SOURCES = [
    {"name": "IV", "url": "https://msi.nga.mil/apology_objects/DailyMemIV.txt", "type": "nga_text"},
    {"name": "XII", "url": "https://msi.nga.mil/apology_objects/DailyMemXII.txt", "type": "nga_text"},
    {"name": "XI", "url": "https://www1.kaiho.mlit.go.jp/TUHO/keiho/cgi//disp_warnings.cgi", "type": "jcg_html"},
]

OUTPUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "warnings.geojson")

# ---------- NGA (IV, XII) patterns ----------
COORD_RE = re.compile(
    r"(\d{1,2})-(\d{2}(?:\.\d+)?)([NS])\s+(\d{1,3})-(\d{2}(?:\.\d+)?)([EW])"
)
HEADER_RE = re.compile(r"^NAVAREA\s+([IVXL]+)\s+(\d+/\d+)", re.MULTILINE)
LIST_ITEM_RE = re.compile(r"^\s*[A-Z]{1,4}\.\s", re.MULTILINE)
AREA_WORDS_RE = re.compile(r"\b(BOUND BY|BOUNDED BY|WITHIN|IN AREA|AREA BOUND)\b", re.IGNORECASE)
RIG_WORDS_RE = re.compile(r"MOBILE OFFSHORE DRILLING UNIT|\bMODU\b", re.IGNORECASE)

# ---------- JCG (NAVAREA XI) patterns ----------
# Matches DMS (28-15-15N), DM (15-03N), with optional decimal parts
JCG_COORD_RE = re.compile(
    r"(\d{1,2})-(\d{1,2}(?:\.\d+)?)(?:-(\d{1,2}(?:\.\d+)?))?([NS])\s+"
    r"(\d{1,3})-(\d{1,2}(?:\.\d+)?)(?:-(\d{1,2}(?:\.\d+)?))?([EW])"
)
JCG_MSG_RE = re.compile(
    r"<STRONG>\s*NO\.(\d{2}-\d{4})\s+Date:(\d{4}/\d{2}/\d{2})\s+\d{2} UTC\s*</STRONG>",
    re.IGNORECASE | re.DOTALL,
)
RADIUS_RE = re.compile(r"RADIUS OF\s+([\d.]+)\s+MILES", re.IGNORECASE)
VOLCANO_RE = re.compile(r"VOLCANO NAME:", re.IGNORECASE)
CANCEL_ONLY_RE = re.compile(r"^\s*CANCEL\b", re.IGNORECASE | re.MULTILINE)


# ---------- helpers ----------
def dms_to_decimal(deg, minutes, seconds, hemi):
    value = float(deg) + float(minutes) / 60.0
    if seconds is not None:
        value += float(seconds) / 3600.0
    if hemi in ("S", "W"):
        value = -value
    return round(value, 5)


def wrap_lon(lon):
    while lon > 180:
        lon -= 360
    while lon < -180:
        lon += 360
    return round(lon, 5)


def dedupe(points):
    cleaned = []
    for c in points:
        if not cleaned or cleaned[-1] != c:
            cleaned.append(c)
    return cleaned


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


# ---------- NGA (IV, XII) ----------
def parse_coords(text):
    points = []
    for m in COORD_RE.finditer(text):
        lat = dms_to_decimal(m.group(1), m.group(2), None, m.group(3))
        lon = wrap_lon(dms_to_decimal(m.group(4), m.group(5), None, m.group(6)))
        points.append([lon, lat])
    return points


def parse_rigs(text):
    rigs = []
    entries = re.split(r"\n\s*(?=(?:\(NEW POSITION\)\s*)?[A-Z]{1,4}\.\s)", text)
    for entry in entries:
        m = COORD_RE.search(entry)
        if not m:
            continue
        name_part = entry[: m.start()]
        name_part = re.sub(r"^\s*[A-Z]{1,4}\.\s*", "", name_part)
        name_part = re.sub(r"\(NEW POSITION\)", "", name_part)
        name = " ".join(name_part.split()).strip()
        lat = dms_to_decimal(m.group(1), m.group(2), None, m.group(3))
        lon = wrap_lon(dms_to_decimal(m.group(4), m.group(5), None, m.group(6)))
        if name:
            rigs.append((name, [lon, lat]))
    return rigs


def split_warnings_nga(text):
    matches = list(HEADER_RE.finditer(text))
    warnings = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        warnings.append({
            "navarea": m.group(1),
            "number": m.group(2),
            "text": text[start:end],
        })
    return warnings


def build_features_nga(warning):
    text = warning["text"]
    label = f"NAVAREA {warning['navarea']} {warning['number']}"

    if RIG_WORDS_RE.search(text):
        features = []
        for name, coord in parse_rigs(text):
            features.append({
                "type": "Feature",
                "properties": {
                    "label": f"{name} ({label})",
                    "text": f"{name}\n{label}",
                    "kind": "rig",
                },
                "geometry": {"type": "Point", "coordinates": coord},
            })
        if features:
            return features

    coords = dedupe(parse_coords(text))
    if not coords:
        return []

    is_list = len(LIST_ITEM_RE.findall(text)) >= 2
    is_area = bool(AREA_WORDS_RE.search(text))

    if is_list and not is_area:
        geometry = (
            {"type": "Point", "coordinates": coords[0]}
            if len(coords) == 1
            else {"type": "MultiPoint", "coordinates": coords}
        )
    elif len(coords) >= 3 and is_area:
        ring = coords + [coords[0]] if coords[0] != coords[-1] else coords
        geometry = {"type": "Polygon", "coordinates": [ring]}
    elif len(coords) == 1:
        geometry = {"type": "Point", "coordinates": coords[0]}
    else:
        geometry = {"type": "MultiPoint", "coordinates": coords}

    return [{
        "type": "Feature",
        "properties": {"label": label, "text": text.strip(), "kind": "warning"},
        "geometry": geometry,
    }]


# ---------- JCG (XI) ----------
def strip_html(fragment):
    """Turn an HTML fragment into plain text with line breaks."""
    text = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def split_messages_jcg(page):
    """Return a list of dicts (number, date, text) for each JCG message on the page."""
    matches = list(JCG_MSG_RE.finditer(page))
    messages = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(page)
        body_html = page[m.end():end]
        body_html = re.split(r"<hr", body_html, flags=re.IGNORECASE)[0]
        messages.append({
            "number": m.group(1),
            "date": m.group(2),
            "text": strip_html(body_html),
        })
    return messages


def jcg_coords(text):
    points = []
    for m in JCG_COORD_RE.finditer(text):
        lat = dms_to_decimal(m.group(1), m.group(2), m.group(3), m.group(4))
        lon = wrap_lon(dms_to_decimal(m.group(5), m.group(6), m.group(7), m.group(8)))
        points.append([lon, lat])
    return dedupe(points)


def build_features_jcg(msg):
    text = msg["text"]
    label = f"NAVAREA XI NO.{msg['number']}"

    # Cancellation-only messages are not plotted
    if CANCEL_ONLY_RE.search(text) and not JCG_COORD_RE.search(text):
        return []

    coords = jcg_coords(text)
    if not coords:
        return []

    # Radius warning (volcano): a point, with the radius kept in properties
    radius_m = RADIUS_RE.search(text)
    if radius_m and VOLCANO_RE.search(text):
        return [{
            "type": "Feature",
            "properties": {
                "label": label,
                "text": text,
                "kind": "warning",
                "radius_miles": float(radius_m.group(1)),
            },
            "geometry": {"type": "Point", "coordinates": coords[0]},
        }]

    # Areas: "AREA BOUNDED BY" or "LINE JOINING" become a polygon
    if re.search(r"AREA BOUNDED BY|LINE JOINING", text, re.IGNORECASE) and len(coords) >= 3:
        ring = coords + [coords[0]] if coords[0] != coords[-1] else coords
        geometry = {"type": "Polygon", "coordinates": [ring]}
    elif len(coords) == 1:
        geometry = {"type": "Point", "coordinates": coords[0]}
    else:
        geometry = {"type": "MultiPoint", "coordinates": coords}

    return [{
        "type": "Feature",
        "properties": {"label": label, "text": text, "kind": "warning"},
        "geometry": geometry,
    }]

def load_existing_xi():
    """Return XI features uploaded from the PC (xi.geojson)."""
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "xi.geojson")
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("features", [])
    except Exception:
        return []

# ---------- main ----------
def main():
    features = []
    for src in SOURCES:
        print(f"Fetching NAVAREA {src['name']}: {src['url']}")
        page = fetch(src["url"])

        if src["type"] == "nga_text":
            for warning in split_warnings_nga(page):
                features.extend(build_features_nga(warning))

        elif src["type"] == "jcg_html":
            msgs = split_messages_jcg(page)
            print(f"NAVAREA XI: page length {len(page)}, messages found {len(msgs)}")
            if not msgs:
                kept = load_existing_xi()
                print(f"NAVAREA XI: blank page, using {len(kept)} features from xi.geojson")
                features.extend(kept)
                continue
            for msg in msgs:
                features.extend(build_features_jcg(msg))

    geojson = {"type": "FeatureCollection", "features": features}
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(geojson, f, indent=2)
    print(f"Wrote {len(features)} features to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
