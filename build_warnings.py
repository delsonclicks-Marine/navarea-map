import io
import json
import re
import urllib.request
from datetime import datetime, timezone

from pypdf import PdfReader

from fetch_xi import fetch_japan_warnings


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def dms_to_decimal(deg, minutes, hemi):
    value = int(deg) + float(minutes) / 60.0
    if hemi in ("S", "W"):
        value = -value
    return round(value, 6)


# ---------------------------------------------------------------------------
# NAVAREA IX (NGA) - coordinate parsing and feature building
# (keep your existing NGA code here unchanged)
# ---------------------------------------------------------------------------

COORD_RE = re.compile(
    r"(\d{1,2})-(\d{1,2}(?:\.\d+)?)([NS])\s+(\d{1,3})-(\d{1,2}(?:\.\d+)?)([EW])"
)


def parse_coords(text):
    points = []
    for m in COORD_RE.finditer(text):
        lat = dms_to_decimal(m.group(1), m.group(2), m.group(3))
        lon = dms_to_decimal(m.group(4), m.group(5), m.group(6))
        points.append([lon, lat])
    return points


def build_feature(warning, coords_fn=parse_coords):
    points = coords_fn(warning["text"])
    if not points:
        return None

    props = {
        "navarea": warning["navarea"],
        "number": warning["number"],
        "date": warning.get("date", ""),
        "text": warning["text"],
    }

    if len(points) == 1:
        geometry = {"type": "Point", "coordinates": points[0]}
    else:
        geometry = {"type": "LineString", "coordinates": points}

    return {"type": "Feature", "properties": props, "geometry": geometry}


# ---------------------------------------------------------------------------
# NAVAREA VIII (India) - in-force PDF
# ---------------------------------------------------------------------------

NAVAREA_VIII_PDF = (
    "https://hydrobharat.gov.in/documents/20117/288109/"
    "Inforce_Navarea+Warn_myd1mduo9.pdf/79a26d86-1707-9290-f367-1d333e45a7d3"
    "?version=1.0&t=1798810994270&download=true"
)

VIII_HEADER_RE = re.compile(r"NAVAREA\s+VIII\s+-\s*(\d+/\d+)")
VIII_TIME_RE = re.compile(r"(\d{6})Z/([A-Z]{3})\s*(\d{2})")
VIII_COORD_RE = re.compile(
    r"(\d{1,2})-(\d{1,2}(?:\.\d+)?)([NS])\s+(\d{1,3})-(\d{1,2}(?:\.\d+)?)([EW])"
)


def fetch_bytes(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
        "Accept": "application/pdf,*/*;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def pdf_to_text(data):
    reader = PdfReader(io.BytesIO(data))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(pages)


def join_split_coords(text):
    # Rejoin coordinates broken across lines, e.g. "18-\n17.5N" -> "18-17.5N"
    return re.sub(r"(\d{1,3}-)\s*\n\s*(\d)", r"\1\2", text)


def parse_navarea_viii(text):
    text = join_split_coords(text)
    lines = text.splitlines()
    warnings = []
    for i, line in enumerate(lines):
        m = VIII_HEADER_RE.search(line)
        if not m:
            continue
        number = m.group(1)

        date = ""
        for j in range(i - 1, max(i - 4, -1), -1):
            tm = VIII_TIME_RE.search(lines[j])
            if tm:
                date = tm.group(0)
                break

        body_lines = []
        for k in range(i + 1, len(lines)):
            if VIII_HEADER_RE.search(lines[k]) or VIII_TIME_RE.fullmatch(lines[k].strip()):
                break
            body_lines.append(lines[k])
        body = "\n".join(
            l for l in body_lines if l.strip() and not set(l.strip()) <= {"-"}
        )

        warnings.append({"navarea": "VIII", "number": number, "date": date, "text": body})
    return warnings


def parse_viii_coords(text):
    points = []
    for m in VIII_COORD_RE.finditer(text):
        lat = dms_to_decimal(m.group(1), m.group(2), m.group(3))
        lon = dms_to_decimal(m.group(4), m.group(5), m.group(6))
        points.append([lon, lat])
    return points


def fetch_navarea_viii():
    data = fetch_bytes(NAVAREA_VIII_PDF)
    text = pdf_to_text(data)
    print(f"  NAVAREA VIII PDF: {len(text)} characters of text")
    return parse_navarea_viii(text)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    features = []

    # NAVAREA IX (NGA)
    print("Fetching NAVAREA IX (NGA)")
    # (keep your existing NGA fetch and feature code here, adding to `features`)

    # NAVAREA XI (Japan)
    print("Fetching NAVAREA XI (Japan)")
    japan_count = 0
    for warning in fetch_japan_warnings():
        feature = build_feature(warning)
        if feature:
            features.append(feature)
            japan_count += 1
    print(f"Added {japan_count} NAVAREA XI features")

    # NAVAREA VIII (India)
    print("Fetching NAVAREA VIII (India)")
    viii_count = 0
    for warning in fetch_navarea_viii():
        feature = build_feature(warning, coords_fn=parse_viii_coords)
        if feature:
            features.append(feature)
            viii_count += 1
    print(f"Added {viii_count} NAVAREA VIII features")

    geojson = {"type": "FeatureCollection", "features": features}
    with open("warnings.geojson", "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False, indent=2)
    print(f"Wrote {len(features)} features to warnings.geojson")


if __name__ == "__main__":
    main()
