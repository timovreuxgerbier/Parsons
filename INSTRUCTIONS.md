# New School Course Scraper

Extracts Fall 2026 open graduate in-person 3-credit courses from https://courses.newschool.edu

## Setup

```bash
pip install -r requirements.txt
```

## Scripts

### Option A — Auto-discovery scraper (tries everything)
```bash
python scrape_newschool.py
```
This script:
1. Fetches the homepage and JS bundles to find API credentials (Algolia, etc.)
2. Falls back to Banner SSB at alvin.newschool.edu
3. Falls back to custom API endpoint probing
4. Prints manual instructions if all automated methods fail

### Option B — Banner SSB direct scraper
```bash
python scrape_banner_ssb.py
```
Targets `alvin.newschool.edu` (The New School's Ellucian Banner SIS) directly.

## Output

Both scripts write `newschool_fall2026_courses.csv` with columns:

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

The site (courses.newschool.edu) is JavaScript-rendered. If the scripts fail:

1. Open https://courses.newschool.edu in Chrome/Firefox
2. Open Developer Tools → Network tab → check "Preserve log"
3. Apply these filters:
   - Term: Fall 2026
   - Campus: New York City
   - Modality: In-Person
   - Level: Graduate
   - Status: Open
4. Watch for a JSON response in the Network tab
5. Copy the request URL + response and provide it for analysis

**OR use the Banner Class Schedule Search:**
https://alvin.newschool.edu/prbn/bwckschd.p_disp_dyn_sched
