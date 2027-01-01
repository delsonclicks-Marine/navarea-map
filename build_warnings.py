import os
import re
import json
import urllib.request

# Sources to start with. Add more NAVAREA URLs to this list later.
SOURCES = [
    "https://msi.nga.mil/apology_objects/DailyMemIV.txt",
    "https://msi.nga.mil/apology_objects/DailyMemXII.txt",
]

OUTPUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "warnings.geojson")

# Matches coordinates like 49-25N 054-00W or 10-11.10N 075-45.10W
COORD_RE = re.compile(
    r"(\d{1,2})-(\d{2}(?:\.\d+)?)([NS])\s+(\d{1,3})-(\d{2}(?:\.\d+)?)([EW])"
)

# Matches a warning header such as "NAVAREA IV 2064/26" or "NAVAREA XII 915/26"
HEADER_RE = re.compile(r"^NAVAREA\s+([IVXL]+)\s+(\d+/\d+)", re.MULTILINE)

# Matches a lettered list item at the start of a line, e.g. "   A. PT REYES 37-55.00N ..."
LIST_ITEM_RE = re.compile(r"^\s*[A-Z]{1,4}\.\s", re.MULTILINE)

# Words that signal the coordinates describe an area boundary
AREA_WORDS_RE = re.compile(r"\b(BOUND BY|BOUNDED BY|WITHIN|IN AREA|AREA BOUND)\b", re.IGNORECASE)

# Words that signal a mobile offshore drilling unit (rig) list
RIG_WORDS_RE = re.compile(r"MOBILE OFFSHORE DRILLING UNIT|\bMODU\b", re.IGNORECASE)


def dms_to_decimal(deg, minutes, hemi):
    """Convert degrees and minutes (decimal minutes allowed) to a signed decimal."""
    value = int(deg) + float(minutes) / 60.0
    if hemi in ("S", "W"):
        value = -value
    return round(value, 5)


def wrap_lon(lon):
    """Keep longitude in the -180 to 180 range."""
    while lon > 180:
        lon -= 360
    while lon < -180:
        lon += 360
    return round(lon, 5)


def parse_coords(text):
    """Return a list of [lon, lat] pairs found in the text, in order."""
    points = []
    for m in COORD_RE.finditer(text):
        lat = dms_to_decimal(m.group(1), m.group(2), m.group(3))
        lon = wrap_lon(dms_to_decimal(m.group(4), m.group(5), m.group(6)))
        points.append([lon, lat])
    return points


def parse_rigs(text):
    """Return a list of (name, [lon, lat]) for each rig in a MODU list.

    Each rig entry starts with a lettered item, and its name may wrap onto
    the next line before the coordinates appear, so we read entry by entry.
    """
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
        lat = dms_to_decimal(m.group(1), m.group(2), m.group(3))
        lon = wrap_lon(dms_to_decimal(m.group(4), m.group(5), m.group(6)))
        if name:
            rigs.append((name, [lon, lat]))
    return rigs


def split_warnings(text):
    """Split the full file into individual warnings, keyed by their header."""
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


def build_features(warning):
    """Turn one warning into one or more GeoJSON features."""
    text = warning["text"]
    label = f"NAVAREA {warning['navarea']} {warning['number']}"

    # Rig lists: one point per rig, marked as kind "rig"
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

    coords = parse_coords(text)
    if not coords:
        return []

    # Remove consecutive duplicate points
    cleaned = []
    for c in coords:
        if not cleaned or cleaned[-1] != c:
            cleaned.append(c)
    coords = cleaned

    is_list = len(LIST_ITEM_RE.findall(text)) >= 2
    is_area = bool(AREA_WORDS_RE.search(text))

    if is_list and not is_area:
        if len(coords) == 1:
            geometry = {"type": "Point", "coordinates": coords[0]}
        else:
            geometry = {"type": "MultiPoint", "coordinates": coords}
    elif len(coords) >= 3 and is_area:
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        geometry = {"type": "Polygon", "coordinates": [coords]}
    elif len(coords) == 1:
        geometry = {"type": "Point", "coordinates": coords[0]}
    else:
        geometry = {"type": "MultiPoint", "coordinates": coords}

    return [{
        "type": "Feature",
        "properties": {"label": label, "text": text.strip(), "kind": "warning"},
        "geometry": geometry,
    }]


def fetch(url):
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def main():
    features = []
    for url in SOURCES:
        print(f"Fetching {url}")
        text = fetch(url)
        for warning in split_warnings(text):
            features.extend(build_features(warning))

    geojson = {"type": "FeatureCollection", "features": features}
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(geojson, f, indent=2)
    print(f"Wrote {len(features)} features to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
