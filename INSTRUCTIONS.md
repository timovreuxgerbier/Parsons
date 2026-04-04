# New School Course Scraper

Extracts Fall 2026 open graduate in-person 3-credit courses from https://courses.newschool.edu

## Setup

```bash
pip install -r requirements.txt
```

## Scripts

### Option A — Banner 8 direct scraper (recommended first)
```bash
python scrape_banner_ssb.py
```
Targets `alvin.newschool.edu/prbn/` — The New School's Ellucian Banner 8.7.x SIS.

**Confirmed technical details (from network analysis):**
- Endpoint: `POST /prbn/bwckschd.p_get_crse_unsec`
- Response: HTML table (parsed with BeautifulSoup)
- Term code: `202610` (YYYY + `10` for Fall)
- Requires `sel_*=dummy` sentinel parameters before each real value (Banner 8 quirk)

### Option B — Auto-discovery scraper (tries all methods)
```bash
python scrape_newschool.py
```
Cascades through:
1. Algolia credentials in JS bundles (if courses.newschool.edu uses Algolia)
2. Unofficial Ellucian Banner REST API at `api.collegeplanner.io`
3. Custom API endpoint probing
4. Banner 8 HTML scraper (fallback)
5. Manual instructions (final fallback)

## Output

Both scripts write `newschool_fall2026_courses.csv`:

| Column | Description |
|--------|-------------|
| `course_code` | e.g. PGDM5330 |
| `crn` | Course Reference Number |
| `title` | Course title |
| `college` | College / School name |
| `faculty` | Instructor name(s) or "TBA" |
| `days` | M/T/W/R/F/S/U |
| `time` | e.g. 6:00 PM-8:50 PM |
| `status` | Open / Waitlist |
| `open_to` | "Degree Students" or "Degree Students with Restrictions" |
| `credits` | 3 |

## Filters Applied

- Term: Fall 2026
- Campus: New York City
- Modality: In-Person
- Level: Graduate
- Credits: 3
- Course Level: 5000, 6000, or 7000
- Status: Open
- Open To: Both "Degree Students" AND "Degree Students with Restrictions" (flagged in `open_to` column)

## If Automated Scraping Fails

**Most likely cause:** Fall 2026 registration hasn't opened in Banner yet.
Check: https://alvin.newschool.edu/prbn/bwckschd.p_disp_dyn_sched — if "Fall 2026" doesn't appear in the Term dropdown, the data isn't available yet.

**Manual fallback:**
1. Open https://courses.newschool.edu in Chrome/Firefox
2. Open Developer Tools → Network tab → check "Preserve log"
3. Apply all filters (Fall 2026, NYC, In-Person, Graduate, Open)
4. Find the JSON XHR/Fetch request in the Network tab
5. Copy the request URL + response and provide it for analysis

**Banner class search (direct):**
https://alvin.newschool.edu/prbn/bwckschd.p_disp_dyn_sched
Select Fall 2026, then set Level=Graduate, Credits 3–3, and run the search.
