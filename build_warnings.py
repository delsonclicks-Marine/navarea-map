import os
import re
import json
import urllib.request
from fetch_xi import fetch_xi_current

# Sources to start with. Add more NAVAREA URLs to this list later.
SOURCES = [
    'https://msi.nga.mil/apology_objects/DailyMemIV.txt',
    'https://msi.nga.mil/apology_objects/DailyMemXII.txt',
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_FILE = os.path.join(BASE_DIR, "warnings.geojson")
JAPAN_FILE = os.path.join(BASE_DIR, "navarea11_japan.html")

# Matches coordinates like 49-25N 054-00W or 10-11.10N 075-45.10W
COORD_RE = re.compile(
    r"(\d{1,2})-(\d{2}(?:\.\d+)?)([NS])\s+(\d{1,3})-(\d{2}(?:\.\d+)?)([EW])"
)

# Matches a warning header such as "NAVAREA IV 2064/26" or "NAVAREA XII 915/26"
HEADER_RE = re.compile(r"^NAVAREA\s+([IVXL]+)\s+(\d+/\d+)", re.MULTILINE)

# Japan header: "NO.26-0568 Date:2026/12/31 12 UTC" (tolerates spaces and odd characters)
JAPAN_HEADER_RE = re.compile(
    r"NO\.\s*(\d{2}-\d{4})\s*Date\s*:\s*(\d{4}/\d{2}/\d{2})"
)

# Japan coordinates: deg-min or deg-min-sec, with N/S and E/W
JAPAN_COORD_RE = re.compile(
    r"(\d{1,2})-(\d{1,2}(?:\.\d+)?)(?:-(\d{1,2}(?:\.\d+)?))?([NS])\s+"
    r"(\d{1,3})-(\d{1,2}(?:\.\d+)?)(?:-(\d{1,2}(?:\.\d+)?))?([EW])"
)


def dms_to_decimal(deg, minutes, hemi):
    """Convert degrees and minutes (decimal minutes allowed) to a signed decimal."""
    value = int(deg) + float(minutes) / 60.0
    if hemi in ("S", "W"):
        value = -value
    return round(value, 5)


def dms3_to_decimal(deg, minutes, seconds, hemi):
    """Convert degrees, minutes and seconds to a signed decimal."""
    value = int(deg) + float(minutes) / 60.0
    if seconds is not None:
        value += float(seconds) / 3600.0
    if hemi in ("S", "W"):
        value = -value
    return round(value, 5)


def parse_coords(text):
    """Return a list of [lon, lat] pairs found in the text, in order (NGA format)."""
    points = []
    for m in COORD_RE.finditer(text):
        lat = dms_to_decimal(m.group(1), m.group(2), m.group(3))
        lon = dms_to_decimal(m.group(4), m.group(5), m.group(6))
        points.append([lon, lat])
    return points


def parse_japan_coords(text):
    """Return a list of [lon, lat] pairs found in a NAVAREA XI block."""
    points = []
    for m in JAPAN_COORD_RE.finditer(text):
        lat = dms3_to_decimal(m.group(1), m.group(2), m.group(3), m.group(4))
        lon = dms3_to_decimal(m.group(5), m.group(6), m.group(7), m.group(8))
        points.append([lon, lat])
    return points


def split_warnings(text):
    """Split the full NGA file into individual warnings, keyed by their header."""
    matches = list(HEADER_RE.finditer(text))
    warnings = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end]
        warnings.append({
            "navarea": m.group(1),
            "number": m.group(2),
            "text": block,
        })
    return warnings


def clean_japan_text(html):
    """Normalise the Japan file: strip HTML tags and non-breaking or hidden characters."""
    text = re.sub(r"<[^>]+>", "\n", html)
    text = text.replace("\xa0", " ").replace("\u200b", "").replace("\u200c", "")
    text = text.replace("\u200d", "").replace("\ufeff", "")
    return text


def split_japan_warnings(html):
    """Split the NAVAREA XI page into individual warnings."""
    text = clean_japan_text(html)
    matches = list(JAPAN_HEADER_RE.finditer(text))
    print(f"  Japan headers found: {len(matches)}")
    warnings = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end]
        warnings.append({
            "navarea": "XI",
            "number": m.group(1),
            "date": m.group(2),
            "text": block,
        })
    return warnings


def build_feature(warning, coords_fn=parse_coords):
    """Turn one warning into a GeoJSON feature (polygon or point)."""
    coords = coords_fn(warning["text"])
    label = f"NAVAREA {warning['navarea']} {warning['number']}"
    if not coords:
        return None

    # Remove consecutive duplicate points
    cleaned = []
    for c in coords:
        if not cleaned or cleaned[-1] != c:
            cleaned.append(c)
    coords = cleaned

    if len(coords) >= 3:
        # Close the ring if it isn't already closed
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        geometry = {"type": "Polygon", "coordinates": [coords]}
    else:
        geometry = {"type": "Point", "coordinates": coords[0]}

    props = {"label": label, "text": warning["text"].strip()}
    if "date" in warning:
        props["date"] = warning["date"]

    return {
        "type": "Feature",
        "properties": props,
        "geometry": geometry,
    }


def fetch(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Upgrade-Insecure-Requests": "1",
        "Referer": "https://www1.kaiho.mlit.go.jp/TUHO/keiho/navarea11_en.html",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            import gzip
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")


def main():
    features = []

    # NGA sources
    for url in SOURCES:
        print(f"Fetching {url}")
        text = fetch(url)
        for warning in split_warnings(text):
            feature = build_feature(warning)
            if feature:
                features.append(feature)

    # NAVAREA XI (Japan): fetch, save the separate file, and add its warnings to the map
    print("Fetching NAVAREA XI (Japan)")
    japan_html = fetch_xi_current()
    with open(JAPAN_FILE, "w", encoding="utf-8") as f:
        f.write(japan_html)
    print(f"Japan XI file updated: {len(japan_html)} characters -> {JAPAN_FILE}")

    japan_count = 0
    for warning in split_japan_warnings(japan_html):
        feature = build_feature(warning, coords_fn=parse_japan_coords)
        if feature:
            features.append(feature)
            japan_count += 1
    print(f"Added {japan_count} NAVAREA XI features")

    geojson = {"type": "FeatureCollection", "features": features}
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(geojson, f, indent=2)
    print(f"Wrote {len(features)} features to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
