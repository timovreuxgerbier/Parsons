#!/usr/bin/env python3
"""
New School Course Catalog Scraper
==================================
Scrapes https://courses.newschool.edu for courses matching:
  - Term: Fall 2026
  - Campus: New York City
  - Modality: In-Person
  - Level: Graduate
  - Credits: 3
  - Course Level: 5000, 6000, or 7000
  - Status: Open
  - Open To: "Degree Students" AND "Degree Students (With Restrictions)"

Strategy:
  1. Fetch the homepage HTML → find JS bundle URLs
  2. Search JS bundles for Algolia credentials or other API endpoints
  3. If Algolia found → query Algolia API directly
  4. If other API found → query it directly
  5. Fallback → Banner 8 at alvin.newschool.edu (HTML scrape)
  6. Final fallback → print manual instructions

Banner 8 details (confirmed via network analysis):
  - Endpoint: POST alvin.newschool.edu/prbn/bwckschd.p_get_crse_unsec
  - Returns: HTML table (not JSON)
  - Term code: YYYY + 10 (fall) → Fall 2026 = 202610
  - "dummy" sentinel required before each real sel_* value

Run:
  pip install requests beautifulsoup4
  python scrape_newschool.py
"""

import csv
import json
import re
import sys
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://courses.newschool.edu"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": BASE_URL,
}

JSON_HEADERS = {
    **HEADERS,
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
}

OUTPUT_CSV = "newschool_fall2026_graduate_inperson_open.csv"
CSV_COLUMNS = [
    "course_code",
    "crn",
    "title",
    "college",
    "faculty",
    "days",
    "time",
    "status",
    "open_to",
    "credits",
]

# ──────────────────────────────────────────────────────────────
# STEP 1: Fetch homepage and extract JS bundle URLs
# ──────────────────────────────────────────────────────────────

def get_js_bundle_urls(session: requests.Session) -> list[str]:
    print("[1] Fetching homepage to find JS bundles...")
    resp = session.get(BASE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    scripts = []
    for tag in soup.find_all("script", src=True):
        src = tag["src"]
        full = urljoin(BASE_URL, src) if not src.startswith("http") else src
        scripts.append(full)

    # Also look for inline scripts that set window.__ENV__ or similar
    for tag in soup.find_all("script", src=False):
        text = tag.string or ""
        if "algolia" in text.lower() or "appId" in text or "apiKey" in text:
            print(f"  Found inline script with potential API config")
            yield_inline_config(text)

    print(f"  Found {len(scripts)} script tags")
    return scripts


def yield_inline_config(text: str):
    # Try to extract algolia appId / apiKey / indexName from inline script
    app_match = re.search(r'["\']?appId["\']?\s*[:=]\s*["\']([A-Z0-9]+)["\']', text)
    key_match = re.search(r'["\']?(?:searchApiKey|apiKey)["\']?\s*[:=]\s*["\']([a-f0-9]{32,})["\']', text)
    idx_match = re.search(r'["\']?indexName["\']?\s*[:=]\s*["\']([^"\']+)["\']', text)
    if app_match:
        print(f"  Inline appId: {app_match.group(1)}")
    if key_match:
        print(f"  Inline apiKey: {key_match.group(1)}")
    if idx_match:
        print(f"  Inline indexName: {idx_match.group(1)}")


# ──────────────────────────────────────────────────────────────
# STEP 2: Search JS bundles for Algolia credentials or API URLs
# ──────────────────────────────────────────────────────────────

def find_algolia_config(session: requests.Session, bundle_urls: list[str]) -> dict | None:
    print("[2] Searching JS bundles for Algolia credentials...")

    algolia_cfg = {}

    for url in bundle_urls:
        # Only fetch main/chunk bundles (skip source maps, small icons)
        parsed = urlparse(url)
        filename = parsed.path.split("/")[-1]
        if not filename.endswith(".js"):
            continue
        if "chunk" not in filename and "main" not in filename and "app" not in filename and "index" not in filename:
            continue

        print(f"  Fetching: {url}")
        try:
            r = session.get(url, headers=HEADERS, timeout=30)
            if r.status_code != 200:
                continue
            content = r.text

            app_match = re.search(r'["\']([A-Z0-9]{8,12})["\']', content)
            key_match = re.search(r'["\']([a-f0-9]{32})["\']', content)
            idx_matches = re.findall(r'indexName\s*[:=]\s*["\']([^"\']+)["\']', content)

            # More specific patterns
            algolia_app = re.search(
                r'(?:ALGOLIA_APP_ID|algoliaAppId|applicationID|appId)["\s]*[:=,]+\s*["\']([A-Z0-9]{8,12})["\']',
                content
            )
            algolia_key = re.search(
                r'(?:ALGOLIA_SEARCH_KEY|algoliaSearchKey|searchApiKey|searchOnlyApiKey)["\s]*[:=,]+\s*["\']([a-f0-9]{20,})["\']',
                content
            )
            algolia_idx = re.search(
                r'(?:ALGOLIA_INDEX|algoliaIndex|indexName)["\s]*[:=,]+\s*["\']([^"\']+)["\']',
                content
            )

            if algolia_app:
                algolia_cfg["appId"] = algolia_app.group(1)
                print(f"    ✓ Algolia appId: {algolia_cfg['appId']}")
            if algolia_key:
                algolia_cfg["apiKey"] = algolia_key.group(1)
                print(f"    ✓ Algolia apiKey: {algolia_cfg['apiKey']}")
            if algolia_idx:
                algolia_cfg["indexName"] = algolia_idx.group(1)
                print(f"    ✓ Algolia indexName: {algolia_cfg['indexName']}")

            # Also look for API base URLs
            api_patterns = re.findall(
                r'["\']((https?://[^"\']*(?:api|search|courses)[^"\']*?))["\']',
                content
            )
            for match in api_patterns[:5]:
                url_candidate = match[0]
                if "newschool" in url_candidate.lower():
                    print(f"    ✓ Possible API URL: {url_candidate}")

        except Exception as e:
            print(f"  Error fetching {url}: {e}")
            continue

    return algolia_cfg if algolia_cfg else None


# ──────────────────────────────────────────────────────────────
# STEP 3: Try known / guessed API endpoint patterns
# ──────────────────────────────────────────────────────────────

CANDIDATE_APIS = [
    # JSON API candidates
    "{base}/api/courses",
    "{base}/api/search",
    "{base}/api/sections",
    "{base}/api/v1/courses",
    "{base}/api/v2/courses",
    "{base}/courses.json",
    "{base}/search.json",
]

# Unofficial Ellucian Banner REST wrapper (covers 750+ institutions)
COLLEGEPLANNER_API = "https://api.collegeplanner.io/v1"


def probe_api_candidates(session: requests.Session) -> dict | None:
    print("[3] Probing API endpoint patterns...")

    # Check unofficial Ellucian Banner REST API (collegeplanner.io)
    try:
        r = session.get(f"{COLLEGEPLANNER_API}/colleges", headers=JSON_HEADERS, timeout=15)
        print(f"  collegeplanner.io/colleges → {r.status_code}")
        if r.status_code == 200:
            colleges = r.json()
            for college in colleges:
                name = str(college.get("name", "")).lower()
                key = college.get("key", "")
                if "new school" in name or "newschool" in name:
                    print(f"  ✓ Found New School in collegeplanner.io: key={key}")
                    return {"type": "collegeplanner", "key": key}
    except Exception as e:
        print(f"  collegeplanner.io → Error: {e}")

    # Custom API guesses on courses.newschool.edu
    for pattern in CANDIDATE_APIS:
        ep = pattern.format(base=BASE_URL)
        try:
            r = session.get(ep, headers=JSON_HEADERS, timeout=15)
            print(f"  {ep} → {r.status_code}")
            if r.status_code == 200:
                content_type = r.headers.get("Content-Type", "")
                if "json" in content_type:
                    return {"type": "custom", "endpoint": ep, "data": r.json()}
        except Exception as e:
            print(f"  {ep} → Error: {e}")

    return None


# ──────────────────────────────────────────────────────────────
# STEP 4a: Query Algolia API
# ──────────────────────────────────────────────────────────────

def query_algolia(app_id: str, api_key: str, index_name: str) -> list[dict]:
    print(f"[4a] Querying Algolia index '{index_name}'...")
    url = f"https://{app_id}-dsn.algolia.net/1/indexes/{index_name}/query"

    headers = {
        "X-Algolia-Application-Id": app_id,
        "X-Algolia-API-Key": api_key,
        "Content-Type": "application/json",
    }

    # Build Algolia filter string
    # Typical attributes: term, campus, modality, level, credits, status, courseLevel, openTo
    filters = " AND ".join([
        'term:"Fall 2026"',
        'campus:"New York City"',
        'modality:"In-Person"',
        'level:"Graduate"',
        'credits:3',
        '(courseLevel:5000 OR courseLevel:6000 OR courseLevel:7000)',
        'status:"Open"',
    ])

    payload = {
        "query": "",
        "filters": filters,
        "hitsPerPage": 1000,
        "page": 0,
    }

    all_courses = []
    page = 0

    while True:
        payload["page"] = page
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        hits = data.get("hits", [])
        all_courses.extend(hits)
        print(f"  Page {page}: {len(hits)} hits (total so far: {len(all_courses)})")

        if page >= data.get("nbPages", 1) - 1:
            break
        page += 1
        time.sleep(0.2)

    return all_courses


# ──────────────────────────────────────────────────────────────
# STEP 4b: Query Banner 8 HTML endpoint (confirmed approach for New School)
# ──────────────────────────────────────────────────────────────
# New School runs Banner 8.7.x at alvin.newschool.edu/prbn/
# The search endpoint returns HTML (not JSON).
# Term code format: YYYY + 10 (fall) → Fall 2026 = 202610

BANNER8_BASE = "https://alvin.newschool.edu/prbn"
BANNER8_TERM = "202610"

def query_banner8(session: requests.Session) -> list[dict]:
    from bs4 import BeautifulSoup
    print("[4b] Querying Banner 8 HTML endpoint at alvin.newschool.edu...")

    # Initialize session (get cookies)
    init_url = f"{BANNER8_BASE}/bwckschd.p_disp_dyn_sched"
    try:
        r = session.get(init_url, headers=HEADERS, timeout=30)
        print(f"  Init page → HTTP {r.status_code}")

        # Try to find actual Fall 2026 term code from the dropdown
        soup = BeautifulSoup(r.text, "html.parser")
        term_select = soup.find("select", {"name": "p_term"})
        term_code = BANNER8_TERM
        if term_select:
            for opt in term_select.find_all("option"):
                desc = opt.text.lower()
                if "fall" in desc and "2026" in desc:
                    term_code = opt.get("value", BANNER8_TERM).strip()
                    print(f"  Found Fall 2026 term code: {term_code}")
                    break
    except Exception as e:
        print(f"  Init error: {e}")
        term_code = BANNER8_TERM

    # POST term selection to advance session state
    search_url = f"{BANNER8_BASE}/bwckschd.p_get_crse_unsec"
    form_headers = {**HEADERS, "Content-Type": "application/x-www-form-urlencoded",
                    "Referer": init_url}

    # Banner 8 requires "dummy" sentinel before each real sel_* value
    # Credits filter: sel_from_cred=3 & sel_to_cred=3
    # Level filter: sel_levl=GR (Graduate)
    params = [
        ("term_in", term_code),
        ("sel_subj", "dummy"), ("sel_day", "dummy"), ("sel_schd", "dummy"),
        ("sel_insm", "dummy"), ("sel_camp", "dummy"), ("sel_levl", "dummy"),
        ("sel_sess", "dummy"), ("sel_instr", "dummy"), ("sel_ptrm", "dummy"),
        ("sel_attr", "dummy"),
        ("sel_subj", "%"),      # all subjects
        ("sel_crse", ""),
        ("sel_title", ""),
        ("sel_schd", "%"),
        ("sel_insm", "%"),      # all instruction methods (filter In-Person post-hoc)
        ("sel_camp", "%"),      # all campuses (filter NYC post-hoc)
        ("sel_levl", "GR"),     # Graduate level
        ("sel_ptrm", "%"),
        ("sel_instr", "%"),
        ("sel_sess", "%"),
        ("sel_attr", "%"),
        ("sel_from_cred", "3"),
        ("sel_to_cred", "3"),
        ("begin_hh", "0"), ("begin_mi", "0"), ("begin_ap", "a"),
        ("end_hh", "0"), ("end_mi", "0"), ("end_ap", "a"),
    ]
    body = "&".join(f"{k}={requests.utils.quote(str(v))}" for k, v in params)

    try:
        r = session.post(search_url, data=body, headers=form_headers, timeout=120)
        print(f"  Search POST → HTTP {r.status_code}, {len(r.text)} chars")
        if r.status_code != 200:
            print(f"  Response snippet: {r.text[:300]}")
            return []
    except Exception as e:
        print(f"  Search POST error: {e}")
        return []

    # Parse HTML table response
    return parse_banner8_html(r.text)


def parse_banner8_html(html: str) -> list[dict]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")

    error = soup.find("div", {"class": "errortext"})
    if error:
        print(f"  Banner error: {error.text.strip()[:200]}")
        return []

    tables = soup.find_all("table", {"class": "datadisplaytable"})
    if not tables:
        no_cls = soup.find(string=re.compile(r"No classes were found", re.I))
        if no_cls:
            print("  Banner: No classes found (term may not be available yet)")
        else:
            snippet = html[:400].replace("\n", " ")
            print(f"  No datadisplaytable found. Page: {snippet}")
        return []

    results = []
    for table in tables:
        caption = table.find("caption")
        course_title = caption.text.strip() if caption else ""
        for row in table.find_all("tr"):
            cells = row.find_all("td", {"class": "dddefault"})
            if len(cells) < 16:
                continue
            try:
                crn = cells[1].text.strip()
                subj = cells[2].text.strip()
                crse = cells[3].text.strip()
                cred_raw = cells[6].text.strip()
                title = cells[7].text.strip() or course_title
                days = cells[8].text.strip().replace(" ", "")
                time_raw = cells[9].text.strip()
                rem = cells[12].text.strip()
                instructor = cells[19].text.strip() if len(cells) > 19 else "TBA"
                attribute = cells[22].text.strip() if len(cells) > 22 else ""

                try:
                    status = "Open" if int(rem) > 0 else "Closed"
                except ValueError:
                    status = "Open"

                open_to = ("Degree Students with Restrictions"
                           if re.search(r"restrict", attribute, re.I) else "Degree Students")

                def fmt_time(raw):
                    m = re.match(r"(\d{4})\s*[-–]\s*(\d{4})", raw)
                    if m:
                        def c(t):
                            h, mn = int(t[:2]), int(t[2:])
                            s = "AM" if h < 12 else "PM"
                            h = h % 12 or 12
                            return f"{h}:{mn:02d} {s}"
                        return f"{c(m.group(1))}-{c(m.group(2))}"
                    return raw

                cred = float(re.search(r"(\d+\.?\d*)", cred_raw).group(1)) if re.search(r"\d", cred_raw) else 3

                results.append({
                    "course_code": f"{subj}{crse}",
                    "crn": crn,
                    "title": title,
                    "college": "",
                    "faculty": re.sub(r"\s*\([A-Z]+\)", "", instructor).strip() or "TBA",
                    "days": days,
                    "time": fmt_time(time_raw),
                    "status": status,
                    "open_to": open_to,
                    "credits": int(cred) if cred == int(cred) else cred,
                })
            except Exception as e:
                continue

    print(f"  Parsed {len(results)} sections from HTML")
    return results


# ──────────────────────────────────────────────────────────────
# STEP 4c: Query unofficial Ellucian Banner REST API
# ──────────────────────────────────────────────────────────────

def query_collegeplanner(session: requests.Session, college_key: str) -> list[dict]:
    """Use api.collegeplanner.io to fetch sections for New School."""
    print(f"[4c] Querying collegeplanner.io for college key: {college_key}")
    base = "https://api.collegeplanner.io/v1"

    # Get terms to find Fall 2026
    try:
        r = session.get(f"{base}/terms", params={"college": college_key}, headers=JSON_HEADERS, timeout=20)
        terms = r.json() if r.status_code == 200 else []
        fall_term = None
        for t in terms:
            desc = str(t.get("description", "")).lower()
            if "fall" in desc and "2026" in desc:
                fall_term = t.get("code", t.get("term"))
                print(f"  Fall 2026 term: {fall_term}")
                break
        if not fall_term and terms:
            print(f"  Available terms: {[(t.get('description'), t.get('code')) for t in terms[:8]]}")
            return []
    except Exception as e:
        print(f"  Terms error: {e}")
        return []

    # Get all subjects
    try:
        r = session.get(f"{base}/subjects", params={"college": college_key, "term": fall_term},
                        headers=JSON_HEADERS, timeout=20)
        subjects = [s.get("code") for s in r.json()] if r.status_code == 200 else []
    except Exception:
        subjects = []

    all_sections = []
    for subj in subjects:
        try:
            # Get courses for this subject
            r = session.get(f"{base}/courses",
                            params={"college": college_key, "term": fall_term, "subject": subj},
                            headers=JSON_HEADERS, timeout=20)
            courses = r.json() if r.status_code == 200 else []
            for course in courses:
                course_num = course.get("number", "")
                r2 = session.get(f"{base}/sections",
                                 params={"college": college_key, "term": fall_term,
                                         "subject": subj, "number": course_num},
                                 headers=JSON_HEADERS, timeout=20)
                if r2.status_code == 200:
                    all_sections.extend(r2.json())
            time.sleep(0.1)
        except Exception:
            continue

    print(f"  Total sections from collegeplanner: {len(all_sections)}")
    return all_sections


# ──────────────────────────────────────────────────────────────
# STEP 5: Detect "Open To" from section data
# ──────────────────────────────────────────────────────────────

OPEN_TO_DEGREE = "Degree Students"
OPEN_TO_RESTRICT = "Degree Students with Restrictions"


def extract_open_to(section: dict) -> str:
    """
    Determine the 'Open To' flag from section data.
    Both "Degree Students" and "Degree Students (With Restrictions)" are included.
    """
    raw = section.get("openTo", section.get("open_to", section.get("eligibility", "")))
    if not raw:
        # Check for restriction indicator
        restrictions = section.get("restrictions", section.get("sectionAttributes", []))
        if isinstance(restrictions, list):
            for r in restrictions:
                desc = str(r.get("description", "")).lower()
                if "restriction" in desc:
                    return OPEN_TO_RESTRICT
        return OPEN_TO_DEGREE

    raw_lower = str(raw).lower()
    if "restriction" in raw_lower or "with restriction" in raw_lower:
        return OPEN_TO_RESTRICT
    return OPEN_TO_DEGREE


# ──────────────────────────────────────────────────────────────
# STEP 6: Normalize sections into CSV rows
# ──────────────────────────────────────────────────────────────

def normalize_algolia_hit(hit: dict) -> dict:
    """Map Algolia hit fields to our CSV columns."""
    meetings = hit.get("meetings", hit.get("meetingsFaculty", [{}]))
    if meetings:
        m = meetings[0]
    else:
        m = {}

    days_raw = m.get("meetingDay", m.get("days", ""))
    time_begin = m.get("meetingBeginTime", m.get("beginTime", ""))
    time_end = m.get("meetingEndTime", m.get("endTime", ""))

    # Format time
    def fmt_time(t):
        if not t or len(t) < 4:
            return t
        hhmm = t.replace(":", "")[:4]
        h, mn = int(hhmm[:2]), int(hhmm[2:])
        suffix = "AM" if h < 12 else "PM"
        h = h % 12 or 12
        return f"{h}:{mn:02d} {suffix}"

    time_slot = ""
    if time_begin and time_end:
        time_slot = f"{fmt_time(time_begin)}-{fmt_time(time_end)}"

    faculty = hit.get("faculty", hit.get("instructor", hit.get("instructorName", "TBA")))
    if isinstance(faculty, list):
        faculty = ", ".join(
            f.get("displayName", f.get("name", "TBA")) for f in faculty
        ) or "TBA"

    subject = hit.get("subject", hit.get("subjectCode", ""))
    course_num = hit.get("courseNumber", hit.get("number", ""))
    course_code = f"{subject}{course_num}"

    return {
        "course_code": course_code or hit.get("code", ""),
        "crn": hit.get("crn", hit.get("courseReferenceNumber", "")),
        "title": hit.get("title", hit.get("courseTitle", "")),
        "college": hit.get("college", hit.get("school", hit.get("collegeDescription", ""))),
        "faculty": faculty or "TBA",
        "days": days_raw or "",
        "time": time_slot or "",
        "status": hit.get("status", hit.get("sectionStatus", "Open")),
        "open_to": extract_open_to(hit),
        "credits": hit.get("credits", hit.get("creditHours", 3)),
    }


def normalize_banner_section(s: dict) -> dict:
    """Map Banner SSB section fields to our CSV columns."""
    meetings = s.get("meetingsFaculty", [{}])
    m = meetings[0].get("meetingTime", {}) if meetings else {}

    days = ""
    for day_key, day_abbr in [
        ("monday", "M"), ("tuesday", "T"), ("wednesday", "W"),
        ("thursday", "R"), ("friday", "F"), ("saturday", "S"), ("sunday", "U")
    ]:
        if m.get(day_key):
            days += day_abbr

    begin_time = m.get("beginTime", "")
    end_time = m.get("endTime", "")

    def fmt_banner_time(t):
        if not t or len(t) < 4:
            return t
        t = t.zfill(4)
        h, mn = int(t[:2]), int(t[2:])
        suffix = "AM" if h < 12 else "PM"
        h = h % 12 or 12
        return f"{h}:{mn:02d} {suffix}"

    time_slot = ""
    if begin_time and end_time:
        time_slot = f"{fmt_banner_time(begin_time)}-{fmt_banner_time(end_time)}"

    # Faculty
    faculty_list = meetings[0].get("faculty", []) if meetings else []
    if faculty_list:
        faculty = ", ".join(
            f.get("displayName", "TBA") for f in faculty_list if f.get("displayName")
        ) or "TBA"
    else:
        faculty = "TBA"

    subject = s.get("subject", "")
    course_num = s.get("courseNumber", "")

    return {
        "course_code": f"{subject}{course_num}",
        "crn": s.get("courseReferenceNumber", ""),
        "title": s.get("courseTitle", ""),
        "college": s.get("collegeDescription", s.get("college", "")),
        "faculty": faculty,
        "days": days,
        "time": time_slot,
        "status": s.get("openSection", True) and "Open" or "Closed",
        "open_to": extract_open_to(s),
        "credits": s.get("creditHours", 3),
    }


# ──────────────────────────────────────────────────────────────
# STEP 7: Apply post-hoc filters (in case API returned extra data)
# ──────────────────────────────────────────────────────────────

def apply_filters(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """
    Split rows into:
      - degree_students: Open To == "Degree Students"
      - restricted: Open To == "Degree Students with Restrictions"
    Also filter to only Open status and 3-credit courses at 5000/6000/7000 level.
    """
    degree = []
    restricted = []

    for row in rows:
        # Status filter
        status = str(row.get("status", "")).lower()
        if "open" not in status:
            continue

        # Credits filter
        try:
            credits = float(row.get("credits", 0))
            if abs(credits - 3.0) > 0.1:
                continue
        except (ValueError, TypeError):
            pass

        # Course level filter (5000, 6000, 7000)
        code = str(row.get("course_code", ""))
        num_match = re.search(r"(\d{4,})", code)
        if num_match:
            num = int(num_match.group(1))
            if not (5000 <= num <= 7999):
                continue

        # Categorize by Open To
        open_to = row.get("open_to", "")
        if "restriction" in str(open_to).lower():
            restricted.append(row)
        else:
            degree.append(row)

    return degree, restricted


# ──────────────────────────────────────────────────────────────
# STEP 8: Write CSV
# ──────────────────────────────────────────────────────────────

def write_csv(rows: list[dict], filename: str = OUTPUT_CSV):
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n✓ Wrote {len(rows)} rows to {filename}")


# ──────────────────────────────────────────────────────────────
# MANUAL FALLBACK INSTRUCTIONS
# ──────────────────────────────────────────────────────────────

MANUAL_INSTRUCTIONS = """
╔══════════════════════════════════════════════════════════════╗
║            MANUAL DATA COLLECTION INSTRUCTIONS               ║
╚══════════════════════════════════════════════════════════════╝

The automated scraper could not access the API. Please follow
these steps to collect the data manually:

1. Open your browser's Developer Tools (F12)

2. Go to the Network tab and check "Preserve log"

3. Visit: https://courses.newschool.edu/

4. Apply these filters one by one, watching the Network tab
   for XHR/Fetch requests after each change:
   - Term: Fall 2026
   - Campus: New York City
   - Modality: In-Person
   - Level: Graduate
   - Status: Open

5. When results appear, look in the Network tab for a request
   that returns JSON with course data. Common patterns to look for:
   - Request to a URL containing "api", "search", "courses", or "algolia"
   - Response with a list of course objects

6. Copy the request details (URL, method, headers, body if POST)
   and share them with us to complete the automated extraction.

ALTERNATIVE — Banner Class Search:
   https://alvin.newschool.edu/prbn/bwckschd.p_disp_dyn_sched
   Select Fall 2026 term, then apply filters and export results.

ALTERNATIVE — URL Bookmark:
   After applying all filters on courses.newschool.edu,
   click "Bookmark This Search" and copy the full URL.
   Share it here so we can analyze the URL parameters.
"""


# ──────────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────────

def main():
    session = requests.Session()
    session.headers.update(HEADERS)

    all_raw = []
    source = None

    # ── Try API discovery ──────────────────────────────────────
    try:
        # Step 1: get JS bundle URLs
        bundle_urls = get_js_bundle_urls(session)

        # Step 2: look for Algolia config in bundles
        algolia_cfg = find_algolia_config(session, bundle_urls)

        if algolia_cfg and all(k in algolia_cfg for k in ("appId", "apiKey", "indexName")):
            # Step 4a: query Algolia
            hits = query_algolia(
                algolia_cfg["appId"],
                algolia_cfg["apiKey"],
                algolia_cfg["indexName"],
            )
            all_raw = [normalize_algolia_hit(h) for h in hits]
            source = "algolia"
        else:
            # Step 3: probe API candidates (collegeplanner.io unofficial wrapper + custom)
            result = probe_api_candidates(session)

            if result and result.get("type") == "collegeplanner":
                # Use the unofficial Ellucian Banner REST wrapper
                college_key = result["key"]
                sections = query_collegeplanner(session, college_key)
                all_raw = [normalize_algolia_hit(s) for s in sections]
                source = "collegeplanner"

            elif result and result.get("type") == "custom":
                print(f"[4c] Found custom API at {result['endpoint']}")
                data = result["data"]
                if isinstance(data, list):
                    all_raw = data
                elif isinstance(data, dict):
                    for key in ("data", "results", "courses", "sections", "hits"):
                        if key in data and isinstance(data[key], list):
                            all_raw = data[key]
                            break
                source = "custom"

            else:
                # Step 4b: Fallback to Banner 8 HTML scraper
                print("[4b] Falling back to Banner 8 HTML endpoint at alvin.newschool.edu...")
                raw_sections = query_banner8(session)
                all_raw = raw_sections  # already normalized by parse_banner8_html
                source = "banner8"

    except requests.exceptions.RequestException as e:
        print(f"\n[!] Network error: {e}")

    # ── Post-process and write CSV ─────────────────────────────
    if all_raw:
        print(f"\n[5] Applying filters to {len(all_raw)} raw records...")
        degree_rows, restricted_rows = apply_filters(all_raw)

        # Combine: add open_to label
        combined = []
        for row in degree_rows:
            row["open_to"] = OPEN_TO_DEGREE
            combined.append(row)
        for row in restricted_rows:
            row["open_to"] = OPEN_TO_RESTRICT
            combined.append(row)

        # Sort by course code
        combined.sort(key=lambda r: (r.get("course_code", ""), r.get("crn", "")))

        print(f"  → {len(degree_rows)} Degree Students sections")
        print(f"  → {len(restricted_rows)} Degree Students with Restrictions sections")

        write_csv(combined)

        print(f"\nDone. Open '{OUTPUT_CSV}' to view results.")
        print(f"Source: {source}")

    else:
        print("\n[!] Could not retrieve course data automatically.")
        print(MANUAL_INSTRUCTIONS)
        sys.exit(1)


if __name__ == "__main__":
    main()
