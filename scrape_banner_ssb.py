#!/usr/bin/env python3
"""
New School Banner SSB Direct Scraper
=====================================
Targets the Banner Student Self-Service (SSB) system at alvin.newschool.edu,
which is the backend that powers The New School's course registration.

Banner SSB 9 (Ellucian) exposes a REST-like JSON API at:
  /StudentRegistrationSsb/ssb/

This script:
  1. Gets available terms to find the Fall 2026 term code
  2. Initializes a search session for that term
  3. Paginates through all sections with appropriate filters
  4. Outputs a CSV

Run:
  pip install requests
  python scrape_banner_ssb.py
"""

import csv
import json
import re
import sys
import time

import requests

BANNER_BASE = "https://alvin.newschool.edu"
SSB_BASE = f"{BANNER_BASE}/StudentRegistrationSsb/ssb"

OUTPUT_CSV = "newschool_fall2026_courses.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": f"{SSB_BASE}/registration/registration",
    "Connection": "keep-alive",
}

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


def get_terms(session: requests.Session) -> list[dict]:
    """Fetch available registration terms."""
    url = f"{SSB_BASE}/classSearch/getTerms"
    params = {"searchTerm": "", "offset": 1, "max": 50, "uniqueSessionId": ""}
    try:
        r = session.get(url, params=params, headers=HEADERS, timeout=20)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"  getTerms failed: {e}")
        return []


def find_fall2026_term(terms: list[dict]) -> str | None:
    """Find the Fall 2026 term code."""
    for t in terms:
        desc = str(t.get("description", "")).lower()
        code = str(t.get("code", ""))
        if "fall" in desc and "2026" in desc:
            print(f"  Found: {t.get('description')} → code={code}")
            return code
    print(f"  Available terms: {[(t.get('description'), t.get('code')) for t in terms[:10]]}")
    return None


def init_search_session(session: requests.Session, term_code: str) -> bool:
    """Initialize a class search session for the given term (required by Banner SSB)."""
    url = f"{SSB_BASE}/term/search"
    params = {"mode": "search"}
    data = {"term": term_code, "studyPath": "", "studyPathText": "", "startDatepicker": "", "endDatepicker": ""}
    try:
        r = session.post(url, params=params, data=data, headers={**HEADERS, "Content-Type": "application/x-www-form-urlencoded"}, timeout=20)
        print(f"  term/search → {r.status_code}")
        return r.status_code == 200
    except Exception as e:
        print(f"  term/search failed: {e}")
        return False


def reset_data_form(session: requests.Session, term_code: str):
    """Reset the data form (required before each new search in Banner SSB)."""
    url = f"{SSB_BASE}/classSearch/resetDataForm"
    try:
        r = session.post(url, data={"uniqueSessionId": "", "term": term_code},
                         headers={**HEADERS, "Content-Type": "application/x-www-form-urlencoded"}, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def get_campus_codes(session: requests.Session, term_code: str) -> list[dict]:
    """Fetch available campus codes to find NYC campus."""
    url = f"{SSB_BASE}/classSearch/get_campus"
    params = {"term": term_code, "offset": 1, "max": 50, "searchTerm": ""}
    try:
        r = session.get(url, params=params, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []


def get_instructional_methods(session: requests.Session, term_code: str) -> list[dict]:
    """Fetch instructional method codes to find In-Person."""
    url = f"{SSB_BASE}/classSearch/get_instructionalMethod"
    params = {"term": term_code, "offset": 1, "max": 50, "searchTerm": ""}
    try:
        r = session.get(url, params=params, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return []


def search_sections(
    session: requests.Session,
    term_code: str,
    campus_codes: list[str],
    instr_method_codes: list[str],
    page_offset: int = 0,
    page_size: int = 500,
) -> dict:
    """
    Call Banner SSB searchResults endpoint with filters.
    Returns the raw response dict.
    """
    url = f"{SSB_BASE}/searchResults/searchResults"

    params = {
        "txt_term": term_code,
        "pageOffset": page_offset,
        "pageMaxSize": page_size,
        "sortColumn": "subjectDescription",
        "sortDirection": "asc",
    }

    # Campus filter
    for i, c in enumerate(campus_codes):
        params[f"txt_campus[{i}]"] = c

    # Instructional method (In-Person)
    for i, m in enumerate(instr_method_codes):
        params[f"txt_instructionalMethod[{i}]"] = m

    # Level: Graduate
    params["txt_acadCareer"] = "GRAD"

    # Open sections only
    params["chk_open_only"] = "true"
    params["openSectionsOnly"] = "true"

    try:
        r = session.get(url, params=params, headers=HEADERS, timeout=60)
        print(f"  searchResults offset={page_offset} → HTTP {r.status_code}")
        if r.status_code == 200:
            return r.json()
        else:
            print(f"  Response: {r.text[:300]}")
    except Exception as e:
        print(f"  searchResults error: {e}")

    return {}


def fmt_banner_time(t: str) -> str:
    if not t or len(t) < 3:
        return t or ""
    t = t.zfill(4)
    h, mn = int(t[:2]), int(t[2:])
    suffix = "AM" if h < 12 else "PM"
    h = h % 12 or 12
    return f"{h}:{mn:02d} {suffix}"


def normalize_section(s: dict) -> dict:
    meetings = s.get("meetingsFaculty", [])
    m = {}
    faculty_list = []

    if meetings:
        m = meetings[0].get("meetingTime", {})
        faculty_list = meetings[0].get("faculty", [])

    # Days
    days = ""
    for day_key, day_abbr in [
        ("monday", "M"), ("tuesday", "T"), ("wednesday", "W"),
        ("thursday", "R"), ("friday", "F"), ("saturday", "S"), ("sunday", "U"),
    ]:
        if m.get(day_key):
            days += day_abbr

    # Time
    begin_time = m.get("beginTime", "")
    end_time = m.get("endTime", "")
    time_slot = ""
    if begin_time and end_time:
        time_slot = f"{fmt_banner_time(begin_time)}-{fmt_banner_time(end_time)}"

    # Faculty
    faculty = ", ".join(
        f.get("displayName", "TBA") for f in faculty_list if f.get("displayName")
    ) or "TBA"

    # Status
    open_flag = s.get("openSection", s.get("status") == "Open")
    status = "Open" if open_flag else "Closed"

    # Wait list
    if s.get("waitAvail", 0) and not open_flag:
        status = "Waitlist"

    # Credits
    credits = s.get("creditHours", s.get("creditHourLow", s.get("creditHourHigh", 3)))

    # Open To: check section attributes / restrictions
    open_to = detect_open_to(s)

    return {
        "course_code": f"{s.get('subject', '')}{s.get('courseNumber', '')}",
        "crn": s.get("courseReferenceNumber", ""),
        "title": s.get("courseTitle", ""),
        "college": s.get("collegeDescription", s.get("college", "")),
        "faculty": faculty,
        "days": days,
        "time": time_slot,
        "status": status,
        "open_to": open_to,
        "credits": credits,
    }


def detect_open_to(s: dict) -> str:
    """
    Infer whether section is 'Degree Students' or 'Degree Students with Restrictions'.
    Banner stores this in section attributes / restrictions.
    """
    # Check sectionAttributes
    attrs = s.get("sectionAttributes", [])
    for attr in attrs:
        desc = str(attr.get("description", "")).lower()
        code = str(attr.get("code", "")).upper()
        if "restriction" in desc or code in ("RS", "RST", "R"):
            return "Degree Students with Restrictions"

    # Check courseAttributes
    for attr in s.get("courseAttributes", []):
        desc = str(attr.get("description", "")).lower()
        if "restriction" in desc:
            return "Degree Students with Restrictions"

    # Check reservedSeats (if any seats are reserved, it has restrictions)
    reserved = s.get("reservedSeatsAvailable", s.get("reservedSeats", 0))
    if isinstance(reserved, (int, float)) and reserved > 0:
        return "Degree Students with Restrictions"

    return "Degree Students"


def apply_post_filters(rows: list[dict]) -> list[dict]:
    """
    Apply course-level filter (5000-7999) and credits=3 filter.
    These may not be filterable via Banner SSB params directly.
    """
    filtered = []
    for row in rows:
        # Credits
        try:
            c = float(row.get("credits", 0))
            if abs(c - 3.0) > 0.1:
                continue
        except (ValueError, TypeError):
            pass

        # Course level
        code = str(row.get("course_code", ""))
        m = re.search(r"(\d{4,})", code)
        if m:
            num = int(m.group(1))
            if not (5000 <= num <= 7999):
                continue

        filtered.append(row)

    return filtered


def write_csv(rows: list[dict], filename: str = OUTPUT_CSV):
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n✓ Wrote {len(rows)} rows to: {filename}")


def main():
    session = requests.Session()

    print("=" * 60)
    print("New School Banner SSB Course Scraper")
    print("=" * 60)

    # Step 1: Get terms
    print("\n[1] Fetching available terms...")
    terms = get_terms(session)
    if not terms:
        print("  ERROR: Could not fetch terms from Banner SSB.")
        print("  Is alvin.newschool.edu accessible from this network?")
        sys.exit(1)

    term_code = find_fall2026_term(terms)
    if not term_code:
        print(f"\n  Fall 2026 not found. Available terms:")
        for t in terms:
            print(f"    {t.get('description'):40} code={t.get('code')}")
        print("\n  Try updating the term search in get_terms() or set term_code manually below.")
        sys.exit(1)

    print(f"  Using term code: {term_code}")

    # Step 2: Init search session
    print("\n[2] Initializing search session...")
    init_search_session(session, term_code)
    reset_data_form(session, term_code)

    # Step 3: Get campus codes
    print("\n[3] Fetching campus codes...")
    campus_data = get_campus_codes(session, term_code)
    print(f"  Available campuses: {[(c.get('description'), c.get('code')) for c in campus_data[:15]]}")

    # Find New York City campus
    nyc_codes = []
    for c in campus_data:
        desc = str(c.get("description", "")).lower()
        if "new york" in desc or "nyc" in desc or "manhattan" in desc:
            nyc_codes.append(c["code"])
            print(f"  NYC campus: {c.get('description')} → {c.get('code')}")

    if not nyc_codes:
        print("  Could not auto-detect NYC campus code. Trying without campus filter.")

    # Step 4: Get instructional method codes
    print("\n[4] Fetching instructional method codes...")
    instr_methods = get_instructional_methods(session, term_code)
    print(f"  Methods: {[(m.get('description'), m.get('code')) for m in instr_methods[:15]]}")

    # Find In-Person
    inperson_codes = []
    for m in instr_methods:
        desc = str(m.get("description", "")).lower()
        code = str(m.get("code", ""))
        if "in-person" in desc or "in person" in desc or "face" in desc or code.upper() in ("P", "IP", "F2F"):
            inperson_codes.append(code)
            print(f"  In-Person: {m.get('description')} → {code}")

    if not inperson_codes:
        print("  Could not auto-detect In-Person code. Trying without modality filter.")

    # Step 5: Paginate through all sections
    print("\n[5] Fetching sections...")
    all_sections = []
    page_offset = 0
    page_size = 500

    while True:
        result = search_sections(
            session,
            term_code,
            campus_codes=nyc_codes,
            instr_method_codes=inperson_codes,
            page_offset=page_offset,
            page_size=page_size,
        )

        sections = result.get("data", [])
        total_count = result.get("totalCount", 0)

        if not sections:
            print("  No more sections returned.")
            break

        all_sections.extend(sections)
        print(f"  Got {len(sections)} sections (running total: {len(all_sections)} / {total_count})")

        if len(all_sections) >= total_count or len(sections) < page_size:
            break

        page_offset += page_size
        time.sleep(0.5)

    if not all_sections:
        print("\n[!] No sections found via Banner SSB API.")
        print("    Possible reasons:")
        print("    1. Fall 2026 registration not yet open in Banner")
        print("    2. Banner SSB requires additional session cookies (try running from a browser network inspection)")
        print("    3. The campus/modality filter codes were wrong and eliminated all results")
        sys.exit(1)

    # Step 6: Normalize
    print(f"\n[6] Normalizing {len(all_sections)} sections...")
    rows = [normalize_section(s) for s in all_sections]

    # Step 7: Post-filter (credits=3, level 5000-7999)
    print("[7] Applying post-filters (credits=3, level 5000-7999)...")
    filtered = apply_post_filters(rows)
    print(f"  → {len(filtered)} sections after filtering")

    # Count by open_to
    degree = [r for r in filtered if "restriction" not in r.get("open_to", "").lower()]
    restricted = [r for r in filtered if "restriction" in r.get("open_to", "").lower()]
    print(f"  → {len(degree)} 'Degree Students'")
    print(f"  → {len(restricted)} 'Degree Students with Restrictions'")

    # Sort
    filtered.sort(key=lambda r: (r.get("course_code", ""), r.get("crn", "")))

    # Step 8: Write CSV
    write_csv(filtered)


if __name__ == "__main__":
    main()
