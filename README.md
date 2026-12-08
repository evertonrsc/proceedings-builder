# Proceedings builder

1. `pip install -r requirements.txt`

# if error: externally-managed-environment
1.1 `python3 -m venv venv`
1.2 `source venv/bin/activate`
1.3 `python3 -m pip install -r requirements.txt`

2. Put author PDFs in `papers/` (order = filename order, e.g. 001_*.pdf).

3. Edit `config.yaml` (cover info, committees URL, font).

4. `python build_proceedings.py --report` -> check extracted titles/authors; fix any
   flagged ones in `overrides.csv` (`filename,title,authors` with authors split by `;`).

5. `python build_proceedings.py` -> `proceedings.pdf` (cover, committees, TOC, papers; with bookmarks).
Committees: scraped by heading text (configurable regexes or CSS selectors); a good scrape refreshes
`committees_cache.yaml`, which is the fallback if the site is down. `--no-scrape` forces the cache;
`committees.manual_file` bypasses scraping.

Times New Roman: install it or point `font.font_dir` at its TTFs; otherwise a metric-compatible
clone (Liberation Serif / TeX Gyre Termes) is used with a warning (`allow_fallback: false` forbids that).
