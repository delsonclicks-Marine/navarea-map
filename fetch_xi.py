import datetime
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

BASE = "https://www1.kaiho.mlit.go.jp/TUHO/keiho/cgi//"
PAGE = "https://www1.kaiho.mlit.go.jp/TUHO/keiho/navarea11_en.html"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")


def post(name, data):
    """Send a form POST to one of the MLIT CGI scripts and return the raw bytes."""
    req = urllib.request.Request(
        BASE + name,
        data=urllib.parse.urlencode(data).encode(),
        headers={
            "User-Agent": UA,
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://www1.kaiho.mlit.go.jp",
            "Referer": PAGE,
        },
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def fetch_xi(year, type_="NAVAREA11", lang="EG"):
    """Return the HTML of all warnings listed for one year ('' if there are none)."""
    xml = post("warnings.cgi", {"YEAR": year, "TYPE": type_, "LANG": lang})
    root = ET.fromstring(xml)
    tanas = [(m.findtext("tana") or "").strip() for m in root.iter("Member")]
    tanas = [t for t in tanas if t]
    if not tanas:
        return ""
    body = post("disp_warnings.cgi", {
        "TYPE": type_,
        "TANA": "".join(t + ":" for t in tanas),
        "LANG": lang,
    })
    return body.decode("utf-8", errors="replace")


def fetch_xi_current():
    """Fetch last year's and this year's warnings, so none are missed at New Year."""
    this_year = datetime.date.today().year
    parts = []
    for year in (this_year - 1, this_year):
        html = fetch_xi(year)
        if html:
            parts.append(html)
    return "\n".join(parts)


if __name__ == "__main__":
    html = fetch_xi_current()
    with open("navarea11_japan.html", "w", encoding="utf-8") as f:
        f.write(html)
    print("Saved", len(html), "characters to navarea11_japan.html")
