#!/usr/bin/env python3
"""
New School Banner 8 Course Schedule Scraper
=============================================
Targets the Banner 8 (Ellucian) self-service system at:
  https://alvin.newschool.edu/prbn/

Key facts discovered via network analysis:
  - Banner version: 8.7.2.x (not Banner 9 SSB — no JSON API)
  - Main search endpoint: POST bwckschd.p_get_crse_unsec
  - Response format: HTML (tabular), must be parsed with BeautifulSoup
  - Term code pattern: YYYY + semester code (10=Fall, 20=Spring, 30=Summer)
  - Fall 2026 term code: 202610
  - "dummy" sentinel parameters required before each real sel_* value

Run:
  pip install requests beautifulsoup4
  python scrape_banner_ssb.py

Output: newschool_fall2026_courses.csv
"""

import argparse
import csv
import re
import sys
import time

import requests
from bs4 import BeautifulSoup

BANNER_BASE = "https://alvin.newschool.edu/prbn"
TERM_INIT_URL = f"{BANNER_BASE}/bwckschd.p_disp_dyn_sched"
SEARCH_URL = f"{BANNER_BASE}/bwckschd.p_get_crse_unsec"
SECTION_DETAIL_URL = f"{BANNER_BASE}/bwckschd.p_disp_detail_sched"

# Term code: YYYY + 10 (fall). Fall 2026 = 202610
FALL_2026_TERM = "202610"

OUTPUT_CSV = "newschool_fall2026_courses.csv"
DEBUG_HTML_FILE = "banner_response.html"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Content-Type": "application/x-www-form-urlencoded",
    "Referer": TERM_INIT_URL,
    "Origin": "https://alvin.newschool.edu",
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


# ──────────────────────────────────────────────────────────────
# Step 1: Initialize session (get cookies from term selection page)
# ──────────────────────────────────────────────────────────────

def init_session(session: requests.Session) -> list[str]:
    """
    GET the term selection page to establish a session cookie and
    discover available term codes from the <select> dropdown.
    """
    print(f"[1] Initializing session via {TERM_INIT_URL} ...")
    try:
        r = session.get(TERM_INIT_URL, headers=HEADERS, timeout=30)
        r.raise_for_status()
    except Exception as e:
        print(f"  ERROR: {e}")
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    term_select = soup.find("select", {"name": "p_term", "id": "term_input_id"})
    if not term_select:
        # Try alternate selectors
        term_select = soup.find("select", {"name": "p_term"})

    terms = []
    if term_select:
        for opt in term_select.find_all("option"):
            val = opt.get("value", "").strip()
            desc = opt.text.strip()
            if val and val != "None":
                terms.append((val, desc))
                if "fall" in desc.lower() and "2026" in desc:
                    print(f"  ✓ Found Fall 2026 term: code={val}, description='{desc}'")

    if not terms:
        print("  Could not find term selector. Using default Fall 2026 code: 202610")
    else:
        print(f"  Available terms ({len(terms)}): {terms[:8]}")

    return terms


def select_term(session: requests.Session, term_code: str):
    """POST the term selection form to advance the session state."""
    url = f"{BANNER_BASE}/bwckschd.p_disp_dyn_sched"
    data = {"p_term": term_code}
    try:
        r = session.post(url, data=data, headers=HEADERS, timeout=30)
        print(f"  term POST → HTTP {r.status_code}")
    except Exception as e:
        print(f"  term POST error: {e}")


# ──────────────────────────────────────────────────────────────
# Step 2: Fetch available subjects for the term
# ──────────────────────────────────────────────────────────────

def get_subjects(session: requests.Session, term_code: str) -> list[str]:
    """
    POST to get the subject list form, then extract all subject codes.
    This is needed to build batched queries (Banner 8 can time out on
    % wildcard queries with large datasets).
    """
    url = f"{BANNER_BASE}/bwckschd.p_disp_dyn_sched"
    data = {"p_term": term_code}
    try:
        r = session.post(url, data=data, headers=HEADERS, timeout=30)
        r.raise_for_status()
    except Exception as e:
        print(f"  get_subjects POST error: {e}")
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    subj_select = soup.find("select", {"name": "sel_subj", "id": "subj_id"})
    if not subj_select:
        subj_select = soup.find("select", {"name": "sel_subj"})

    subjects = []
    if subj_select:
        for opt in subj_select.find_all("option"):
            val = opt.get("value", "").strip()
            if val and val != "%":
                subjects.append(val)
        print(f"  Found {len(subjects)} subjects")
    else:
        print("  Could not find subject selector; will use wildcard")

    return subjects


# ──────────────────────────────────────────────────────────────
# Step 3: POST the search query
# ──────────────────────────────────────────────────────────────

def build_search_params(term_code: str, subject: str = "%") -> list[tuple]:
    """
    Build the Banner 8 search form parameters.

    Critical: Banner's OWA_UTIL form handler requires a "dummy" sentinel
    value before each real sel_* value. The first occurrence becomes the
    default; the second is the actual user-selected value.

    subject: specific subject code (e.g. "PSAM") or "%" for all.
    """
    params = [
        ("term_in", term_code),
        # Required dummy sentinels (must come before real values)
        ("sel_subj", "dummy"),
        ("sel_day", "dummy"),
        ("sel_schd", "dummy"),
        ("sel_insm", "dummy"),
        ("sel_camp", "dummy"),
        ("sel_levl", "dummy"),
        ("sel_sess", "dummy"),
        ("sel_instr", "dummy"),
        ("sel_ptrm", "dummy"),
        ("sel_attr", "dummy"),
        # Real filter values
        ("sel_subj", subject),       # subject code or % (wildcard = all)
        ("sel_crse", ""),            # course number (blank = all)
        ("sel_title", ""),           # title keyword (blank = all)
        ("sel_schd", "%"),           # schedule type (% = all: LEC, SEM, STU, etc.)
        ("sel_insm", "%"),           # instruction method (% = all; "P" = In-Person)
        ("sel_camp", "%"),           # campus (% = all; NYC campus code TBD)
        ("sel_levl", "GR"),          # level: GR = Graduate
        ("sel_ptrm", "%"),           # part of term
        ("sel_instr", "%"),          # instructor
        ("sel_sess", "%"),           # session
        ("sel_attr", "%"),           # attribute / gen-ed
        ("sel_from_cred", "3"),      # min credit hours
        ("sel_to_cred", "3"),        # max credit hours
        ("begin_hh", "0"),
        ("begin_mi", "0"),
        ("begin_ap", "a"),
        ("end_hh", "0"),
        ("end_mi", "0"),
        ("end_ap", "a"),
    ]
    return params


def search_courses(session: requests.Session, term_code: str, subject: str = "%") -> str:
    """Execute a course search POST and return the raw HTML response body."""
    params = build_search_params(term_code, subject)
    # Encode as form data (list-of-tuples preserves duplicate keys)
    body = "&".join(f"{k}={requests.utils.quote(str(v))}" for k, v in params)

    try:
        r = session.post(
            SEARCH_URL,
            data=body,
            headers=HEADERS,
            timeout=120,
        )
        print(f"  Search ({subject}) → HTTP {r.status_code}, {len(r.text)} chars")
        if r.status_code == 200:
            return r.text
        else:
            print(f"  Error body: {r.text[:200]}")
    except requests.exceptions.Timeout:
        print(f"  Timeout on subject={subject}")
    except Exception as e:
        print(f"  Search error: {e}")
    return ""


# ──────────────────────────────────────────────────────────────
# Step 4: Parse the HTML table response
# ──────────────────────────────────────────────────────────────

# Banner 8 result columns (in order):
BANNER_COLS = [
    "select", "crn", "subj", "crse", "sec", "cmp", "cred", "title",
    "days", "time", "cap", "act", "rem",
    "wl_cap", "wl_act", "wl_rem",
    "xl_cap", "xl_act", "xl_rem",
    "instructor", "date", "location", "attribute",
]


def parse_html_results(html: str) -> list[dict]:
    """
    Parse Banner 8's tabular HTML course search output.

    Banner wraps each course header in a <th class="ddlabel"> and then
    follows it with rows of sections. The structure is:
      <table class="datadisplaytable">
        <caption> — course title row
        <tr>
          <th class="ddheader"> — column headers
        <tr>
          <td class="dddefault"> — section data rows
    """
    soup = BeautifulSoup(html, "html.parser")

    # Check for error messages
    error_div = soup.find("div", {"class": "errortext"})
    if error_div:
        print(f"  Banner error: {error_div.text.strip()[:200]}")
        return []

    # Find the main results table
    tables = soup.find_all("table", {"class": "datadisplaytable"})
    if not tables:
        # Try alternate: no-results message?
        no_sections = soup.find(text=re.compile(r"No classes were found", re.I))
        if no_sections:
            print("  No classes found for this search.")
        else:
            print(f"  Could not find results table. Page snippet: {html[:500]}")
        return []

    results = []

    for table in tables:
        caption = table.find("caption")
        course_title = caption.text.strip() if caption else ""

        rows = table.find_all("tr")
        for row in rows:
            cells = row.find_all("td", {"class": "dddefault"})
            if not cells:
                continue

            # A section row has enough cells
            if len(cells) < 16:
                continue

            try:
                crn = cells[1].text.strip()
                subj = cells[2].text.strip()
                crse = cells[3].text.strip()
                sec = cells[4].text.strip()
                cmp = cells[5].text.strip()
                cred_raw = cells[6].text.strip()
                title = cells[7].text.strip() or course_title
                days = cells[8].text.strip()
                time_slot = cells[9].text.strip()
                cap = cells[10].text.strip()
                act = cells[11].text.strip()
                rem = cells[12].text.strip()
                instructor = cells[19].text.strip() if len(cells) > 19 else "TBA"
                attribute = cells[22].text.strip() if len(cells) > 22 else ""

                # Determine status
                try:
                    remaining = int(rem)
                    status = "Open" if remaining > 0 else "Closed"
                except ValueError:
                    status = "Open"

                # Determine if course is open to degree students with restrictions
                # Banner stores this in the "Attribute" column
                open_to = detect_open_to_from_attribute(attribute, sec)

                results.append({
                    "course_code": f"{subj}{crse}",
                    "crn": crn,
                    "title": title,
                    "college": "",  # Not in Banner 8 table; fetched separately if needed
                    "faculty": clean_instructor(instructor),
                    "days": days.replace(" ", ""),
                    "time": normalize_time(time_slot),
                    "status": status,
                    "open_to": open_to,
                    "credits": parse_credits(cred_raw),
                    # Extra fields for post-filtering
                    "_campus": cmp,
                    "_remaining": rem,
                    "_attribute": attribute,
                    "_section": sec,
                })
            except Exception as e:
                print(f"  Row parse error: {e} — cells: {[c.text.strip()[:20] for c in cells[:10]]}")
                continue

    return results


def clean_instructor(raw: str) -> str:
    """Normalize instructor name from Banner HTML."""
    # Banner sometimes adds "(P)" for primary, "(PI)" for primary instructor
    name = re.sub(r"\s*\([A-Z]+\)\s*", "", raw).strip()
    name = re.sub(r"\s+", " ", name)
    return name or "TBA"


def normalize_time(raw: str) -> str:
    """Convert Banner time like '0600-0850' or '06:00 pm-08:50 pm' to 'H:MM AM-H:MM PM'."""
    raw = raw.strip()
    if not raw or raw.upper() in ("TBA", "N/A", ""):
        return raw

    # Match 'HHMM-HHMM' pattern
    m = re.match(r"(\d{4})\s*[-–]\s*(\d{4})", raw)
    if m:
        def conv(hhmm):
            h, mn = int(hhmm[:2]), int(hhmm[2:])
            suffix = "AM" if h < 12 else "PM"
            h = h % 12 or 12
            return f"{h}:{mn:02d} {suffix}"
        return f"{conv(m.group(1))}-{conv(m.group(2))}"

    # Already formatted
    return raw


def parse_credits(raw: str) -> float | str:
    """Parse credit hours from Banner output."""
    raw = raw.strip()
    m = re.search(r"(\d+\.?\d*)", raw)
    if m:
        val = float(m.group(1))
        return int(val) if val == int(val) else val
    return raw


def detect_open_to_from_attribute(attribute: str, section: str) -> str:
    """
    Infer 'Open To' from the attribute column and section code.
    In Banner 8, sections restricted to degree students with special
    eligibility rules often carry an attribute code or have section
    codes like "R" prefix.
    """
    attr_lower = attribute.lower()
    if (
        "restricted" in attr_lower
        or "restriction" in attr_lower
        or "res" in attr_lower
        or section.upper().startswith("R")
    ):
        return "Degree Students with Restrictions"
    return "Degree Students"


# ──────────────────────────────────────────────────────────────
# Step 5: Post-filters
# ──────────────────────────────────────────────────────────────

def apply_filters(rows: list[dict]) -> list[dict]:
    """
    Apply:
      - Status: Open
      - Credits: 3
      - Course Level: 5000–7999
      - In-Person modality (post-filter if campus/modality not filtered upstream)
    """
    filtered = []
    for row in rows:
        # Open only
        if row.get("status", "").lower() != "open":
            continue

        # Credits = 3
        try:
            if abs(float(row.get("credits", 0)) - 3.0) > 0.1:
                continue
        except (ValueError, TypeError):
            pass

        # Course level 5000–7999
        code = str(row.get("course_code", ""))
        m = re.search(r"(\d{4,})", code)
        if m:
            num = int(m.group(1))
            if not (5000 <= num <= 7999):
                continue

        filtered.append(row)

    return filtered


# ──────────────────────────────────────────────────────────────
# Step 6: Optionally look up college/school from catalog
# ──────────────────────────────────────────────────────────────

# Map of known New School subject prefixes to college names
# (Banner doesn't return college in the schedule table)
SUBJECT_TO_COLLEGE = {
    # Parsons School of Design
    "PSAM": "Parsons School of Design",
    "PSOF": "Parsons School of Design",
    "PSCT": "Parsons School of Design",
    "PSDS": "Parsons School of Design",
    "PSGD": "Parsons School of Design",
    "PSID": "Parsons School of Design",
    "PSFA": "Parsons School of Design",
    "PGTE": "Parsons School of Design",
    "PGMG": "Parsons School of Design",
    "PGDM": "Parsons School of Design",
    "PGSD": "Parsons School of Design",
    # The New School for Social Research / Milano
    "GPSY": "The New School for Social Research",
    "GPLS": "The New School for Social Research",
    "GECO": "The New School for Social Research",
    "GPOL": "The New School for Social Research",
    "GPHI": "The New School for Social Research",
    "GHIS": "The New School for Social Research",
    "GSOC": "The New School for Social Research",
    "LANG": "The New School for Social Research",
    "NMDS": "The New School for Social Research",
    "GANT": "The New School for Social Research",
    "GSAS": "The New School for Social Research",
    "MPAM": "Milano School of Policy, Management, and Environment",
    "MUPP": "Milano School of Policy, Management, and Environment",
    "MENV": "Milano School of Policy, Management, and Environment",
    "MHAD": "Milano School of Policy, Management, and Environment",
    "MNGT": "Milano School of Policy, Management, and Environment",
    "MNGM": "Milano School of Policy, Management, and Environment",
    # School of Jazz and Contemporary Music
    "JCMS": "School of Jazz and Contemporary Music",
    "JCMR": "School of Jazz and Contemporary Music",
    "GJAZ": "School of Jazz and Contemporary Music",
    "CBPD": "College of Performing Arts",
    "GDRA": "College of Performing Arts",
    # Eugene Lang College
    "LCST": "Eugene Lang College of Liberal Arts",
    "LCOD": "Eugene Lang College of Liberal Arts",
    "LCNY": "Eugene Lang College of Liberal Arts",
    # Journalism
    "MJSJ": "School of Media Studies",
    "MSMS": "School of Media Studies",
    "MJRN": "School of Media Studies",
    # College of Performing Arts
    "PDMA": "College of Performing Arts",
    # School of Drama
    "NSRW": "Eugene Lang College of Liberal Arts",
}


def enrich_college(row: dict) -> dict:
    code = str(row.get("course_code", ""))
    subj = re.match(r"([A-Z]+)", code)
    if subj:
        row["college"] = SUBJECT_TO_COLLEGE.get(subj.group(1), "The New School")
    return row


# ──────────────────────────────────────────────────────────────
# Step 7: Write CSV
# ──────────────────────────────────────────────────────────────

def write_csv(rows: list[dict], filename: str = OUTPUT_CSV):
    # Clean up internal fields before writing
    for row in rows:
        for key in list(row.keys()):
            if key.startswith("_"):
                del row[key]

    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n✓ Wrote {len(rows)} rows → {filename}")


# ──────────────────────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="New School Banner 8 Course Scraper")
    parser.add_argument(
        "--debug",
        action="store_true",
        help=(
            "Save the raw HTML response to banner_response.html and exit. "
            "Use this to inspect Banner's actual page structure before parsing."
        ),
    )
    parser.add_argument(
        "--subject",
        default=None,
        help="Limit search to a single subject code (e.g. PSAM). Default: all subjects.",
    )
    args = parser.parse_args()

    session = requests.Session()

    print("=" * 60)
    print("New School Banner 8 Course Scraper — Fall 2026")
    print("=" * 60)

    # Step 1: Init session and discover terms
    terms = init_session(session)

    # Determine term code
    term_code = FALL_2026_TERM
    for code, desc in terms:
        if "fall" in desc.lower() and "2026" in desc:
            term_code = code
            break

    print(f"\nUsing term code: {term_code}")

    # Advance session state to the chosen term
    select_term(session, term_code)

    # Step 2: Get subjects
    print("\n[2] Fetching subject list...")
    subjects = get_subjects(session, term_code)

    # If no subjects found, fall back to wildcard (%)
    if not subjects:
        subjects = ["%"]

    # ------------------------------------------------------------------
    # Debug mode: fetch one page, save raw HTML, and exit so you can
    # inspect Banner's actual structure before rewriting the parser.
    # ------------------------------------------------------------------
    if args.debug:
        debug_subj = args.subject or (subjects[0] if subjects and subjects[0] != "%" else "%")
        print(f"\n[DEBUG] Fetching raw HTML for subject={debug_subj!r} ...")
        html = search_courses(session, term_code, debug_subj)
        if not html:
            print("[DEBUG] Got empty response — cannot save.")
            sys.exit(1)
        with open(DEBUG_HTML_FILE, "w", encoding="utf-8") as fh:
            fh.write(html)
        print(f"[DEBUG] Saved {len(html):,} chars → {DEBUG_HTML_FILE}")
        print(f"[DEBUG] Open that file and look for the table/class structure")
        print(f"        that contains course rows, then update parse_html_results().")
        sys.exit(0)

    # Override subjects list if --subject was passed
    if args.subject:
        subjects = [args.subject]

    # Step 3: Execute searches
    # For large datasets, query subject-by-subject to avoid timeouts.
    # With credits=3 filter and GR level, each query should be manageable.
    print(f"\n[3] Searching courses (term={term_code}, level=GR, credits=3)...")

    all_rows = []
    seen_crns = set()

    if "%" in subjects or len(subjects) == 1 and subjects[0] == "%":
        # Single wildcard query
        html = search_courses(session, term_code, "%")
        if html:
            rows = parse_html_results(html)
            for row in rows:
                crn = row.get("crn", "")
                if crn and crn not in seen_crns:
                    seen_crns.add(crn)
                    all_rows.append(row)
            print(f"  Parsed {len(rows)} sections from wildcard query")
    else:
        # Per-subject queries (more reliable for large institutions)
        for i, subj in enumerate(subjects):
            print(f"  [{i+1}/{len(subjects)}] Subject: {subj}")
            html = search_courses(session, term_code, subj)
            if html:
                rows = parse_html_results(html)
                new_rows = 0
                for row in rows:
                    crn = row.get("crn", "")
                    if crn and crn not in seen_crns:
                        seen_crns.add(crn)
                        all_rows.append(row)
                        new_rows += 1
                print(f"    → {new_rows} new sections (running total: {len(all_rows)})")
            time.sleep(0.5)  # Be polite to the server

    if not all_rows:
        print("\n[!] No sections retrieved.")
        print("\nTroubleshooting:")
        print("  1. Check that alvin.newschool.edu is accessible from your network")
        print("  2. Fall 2026 registration may not be open yet in Banner")
        print("  3. Try visiting the URL manually to verify:")
        print(f"     {TERM_INIT_URL}")
        sys.exit(1)

    print(f"\n[4] Total raw sections: {len(all_rows)}")

    # Step 4: Apply filters
    print("[4] Applying filters (Open, 3 credits, level 5000-7999)...")
    filtered = apply_filters(all_rows)
    print(f"  → {len(filtered)} sections after filtering")

    if not filtered:
        print("\n[!] Filters eliminated all results.")
        print("  This likely means Fall 2026 courses are not yet in Banner,")
        print("  OR the credit/level filters are too restrictive.")
        print(f"  Raw section count before filtering: {len(all_rows)}")
        sys.exit(1)

    # Step 5: Enrich with college names
    print("[5] Enriching with college names...")
    filtered = [enrich_college(row) for row in filtered]

    # Step 6: Sort and categorize
    degree = [r for r in filtered if "restriction" not in r.get("open_to", "").lower()]
    restricted = [r for r in filtered if "restriction" in r.get("open_to", "").lower()]
    print(f"  → {len(degree)} 'Degree Students'")
    print(f"  → {len(restricted)} 'Degree Students with Restrictions'")

    filtered.sort(key=lambda r: (r.get("course_code", ""), r.get("crn", "")))

    # Step 7: Write CSV
    write_csv(filtered)

    print(f"\nDone. Run `open {OUTPUT_CSV}` or view it in Excel / Google Sheets.")


if __name__ == "__main__":
    main()
