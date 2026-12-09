"""Build a single-PDF conference proceedings volume.

The output contains a cover, committee listings, a table of contents, and the
source papers. Front matter is typeset with the configured LaTeX engine;
paper pages are retained, with optional page numbers added during assembly.

Run: ``python3 build_proceedings.py`` 

Optional:

- ``-c config.yaml``: use a different configuration file (default is config.yaml).
- ``--report``: only extract and print titles/authors.
"""

import argparse
import csv
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import NamedTuple

from pymupdf import pymupdf
from pypdf import PdfReader, PdfWriter
import yaml

# LaTeX special characters that must be escaped in text
LATEX_SPECIALS = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}

# Mapping of spacing accents to their combining Unicode equivalents, 
# for PDF text normalization
_ACCENTS = {
    "\u00b4": "\u0301",
    "`": "\u0300",
    "\u02c6": "\u0302",
    "^": "\u0302",
    "\u02dc": "\u0303",
    "~": "\u0303",
    "\u00a8": "\u0308",
    "\u00b8": "\u0327",
    "\u02c7": "\u030c",
    "\u02d8": "\u0306",
    "\u02d9": "\u0307",
    "\u02da": "\u030a",
    "\u00af": "\u0304",
    "\u02dd": "\u030b",
    "\u02db": "\u0328",
}

# Precomputed accent characters for regex patterns (avoid re-escaping)
_ACCENTS_CHARS = "".join(_ACCENTS)

# Regular expression to find spacing accents followed by a letter, 
# allowing for optional whitespace in between
_ACCENT_RE = re.compile(
    rf"([{re.escape(_ACCENTS_CHARS)}])\s?([A-Za-z\u0131\u0237])"
)

# Regular expression to find spacing accents AFTER a letter, 
# allowing for optional whitespace in between
_ACCENT_RE_AFTER = re.compile(
    rf"([A-Za-z\u0131\u0237])\s?([{re.escape(_ACCENTS_CHARS)}])"
)

# Mapping of common ligature characters to their ASCII equivalents, 
# for PDF text normalization
_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
}

class TextLine(NamedTuple):
    """Text and layout data extracted from one PDF text line."""
    font_size: float
    y_position: float
    text: str


def tex(text: str) -> str:
    """Escape LaTeX-special characters in text.

    Args:
        text: Plain text to include in a LaTeX document.
    Returns:
        Text with LaTeX metacharacters escaped.
    """
    return "".join(LATEX_SPECIALS.get(char, char) for char in text)


def fix_accents(text: str) -> str:
    """Normalize accent and ligature artifacts extracted from PDF text.

    Args:
        text: Text extracted from a PDF.
    Returns:
        Unicode-normalized text with spacing accents and ligatures repaired.
    """
    def replace_accent(match):
        base = match.group(2).replace("\u0131", "i").replace("\u0237", "j")
        return base + _ACCENTS[match.group(1)]

    def replace_accent_after(match):
        letter = match.group(1)
        accent = match.group(2)
        return letter + _ACCENTS[accent]

    # Handle spacing accents BEFORE letters (e.g., ´e for é)
    text = _ACCENT_RE.sub(replace_accent, text)
    
    # Handle spacing accents AFTER letters (e.g., c¸ for ç)
    text = _ACCENT_RE_AFTER.sub(replace_accent_after, text)
    
    for ligature, replacement in _LIGATURES.items():
        text = text.replace(ligature, replacement)
    
    # First normalize to NFD to decompose any precomposed characters,
    # then back to NFC to properly combine spacing accents with their 
    # base characters
    text = unicodedata.normalize("NFD", text)
    text = unicodedata.normalize("NFC", text)
    return text


def load_config(path):
    """Load YAML configuration and record its directory for relative paths.

    Args:
        path: YAML configuration file path.
    Returns:
        Configuration mapping with the resolved directory in ``_base``.
    """
    config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    config["_base"] = Path(path).resolve().parent
    return config


def resolve_path(config, path):
    """Resolve a path relative to the loaded configuration file.

    Args:
        config: Configuration mapping returned by ``load_config``.
        path: Absolute path or path relative to the configuration file.
    Returns:
        The resolved ``pathlib.Path``.
    """
    path = Path(path)
    return path if path.is_absolute() else config["_base"] / path


def get_committees(config):
    """Load and validate committee listings from the configured local YAML file.

    Args:
        config: Loaded application configuration containing
            ``committees.local_file``.

    Returns:
        Mapping of committee titles to member-name lists.

    Raises:
        ValueError: If the YAML root or a committee section has an invalid shape.
        FileNotFoundError: If the configured local file does not exist.
        yaml.YAMLError: If the local file is not valid YAML.
    """
    committee_path = resolve_path(config, config["committees"]["local_file"])
    committees = yaml.safe_load(committee_path.read_text(encoding="utf-8"))
    if not isinstance(committees, dict):
        raise ValueError(
            f"Committee file {committee_path} must contain a mapping of titles to names."
        )
    for title, names in committees.items():
        if (
            not isinstance(title, str)
            or not isinstance(names, list)
            or any(not isinstance(name, str) for name in names)
        ):
            raise ValueError(
                f"Invalid committee entry in {committee_path}: expected a title "
                "mapped to a list of member names."
            )
    return committees

# Regular expression to identify affiliation or metadata text in author lines
AFFILIATION_PATTERN = re.compile(
    r"universit|universidade|institut|department|departamento|dept\.|school\b|escola|"
    r"laborator|college|faculty|faculdade|corporation|company|inc\.|ltd|gmbh|"
    r"research|pesquisa|centre|center|centro|cep\b|federal|pontif|@|\.edu|\.com|\.org|"
    r"^abstract|^keywords|^index terms",
    re.I,
)


def _extract_lines(page) -> list[TextLine]:
    """Extract ordered text lines and their layout data from a PDF page.

    The font size comes from the line's longest span, reducing the influence of
    superscript affiliation markers.

    Args:
        page: PyMuPDF page to inspect.
    Returns:
        Text lines ordered by their vertical position.
    """
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            spans = [s for s in l["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = fix_accents("".join(s["text"] for s in l["spans"]).strip())
            main = max(spans, key=lambda s: len(s["text"].strip()))
            out.append(
                TextLine(
                    font_size=round(main["size"], 1),
                    y_position=l["bbox"][1],
                    text=text,
                )
            )
    return sorted(out, key=lambda line: line.y_position)


def _extract_title(lines: list[TextLine]) -> tuple[str, float, int]:
    """Identify the title as a contiguous block in the largest font.

    Args:
        lines: Page text lines ordered by vertical position.
    Returns:
        A tuple of title text, title font size, and the index after its last line.
    """
    title_size = max(line.font_size for line in lines if len(line.text) > 3)
    title_start = next(
        index
        for index, line in enumerate(lines)
        if line.font_size >= title_size - 0.6 and len(line.text) > 3
    )
    title_end = title_start
    while (
        title_end < len(lines)
        and abs(lines[title_end].font_size - title_size) <= 0.6
        and (
            title_end == title_start
            or lines[title_end].y_position - lines[title_end - 1].y_position
            < title_size * 2.2
        )
    ):
        title_end += 1

    title = re.sub(
        r"\s+", " ", " ".join(line.text for line in lines[title_start:title_end])
    ).strip()
    return title, title_size, title_end


def _looks_like_author_text(text: str) -> bool:
    """Apply heuristics to decide whether text before an affiliation is a name.

    Args:
        text: Candidate author text.
    Returns:
        Whether the candidate resembles an author name rather than metadata.
    """
    return (
        bool(re.search(r"[A-Za-z]{2}", text))
        and not re.match(r"\s*\d", text)
        and "/" not in text
        and not re.search(r"\b[A-Z]{2,}\b", text)
    )


def _extract_authors(
    lines: list[TextLine], title_end: int, title_size: float
) -> list[str]:
    """Extract and split author names from lines following a detected title.

    Args:
        lines: Page text lines ordered by vertical position.
        title_end: Index of the first line after the title.
        title_size: Font size of the detected title.
    Returns:
        Author names found before affiliation text or other metadata.
    """
    author_lines = []
    for offset, line in enumerate(lines[title_end:title_end + 8]):
        affiliation = AFFILIATION_PATTERN.search(line.text)
        if affiliation:
            author_text = line.text[:affiliation.start()]
            if _looks_like_author_text(author_text):
                author_lines.append(_clean_author_line(author_text))
            break
        if line.font_size > title_size - 0.5:
            if author_lines:
                break
            continue
        author_lines.append(_clean_author_line(line.text))
        if len(author_lines) >= 3 and offset >= 3:
            break
    return split_authors(", ".join(author_lines))


def _clean_author_line(s):
    """Remove footnote and affiliation markers from an author line.

    Args:
        s: Raw author text line.
    Returns:
        Cleaned author text.
    """
    s = re.sub(
        r"[\*\u2020\u2021\u00a7\u00b6\u2217\u00b9\u00b2\u00b3\u2070-\u2079]",
        "",
        s,
    )
    s = re.sub(r"(?<=[A-Za-z\.\)])\s*\d+(?:,\d+)*\b", "", s)
    return re.sub(r"\s+", " ", s).strip(" ,;")


def split_authors(text):
    """Split an author string and stop when affiliation text begins.

    Args:
        text: Author line or combined author text.
    Returns:
        Individual author names in their original order.
    """
    text = re.sub(r"\s+(and|&)\s+", ", ", text, flags=re.I)
    authors = []
    for candidate in re.split(r"[,;]", text):
        candidate = candidate.strip()
        if AFFILIATION_PATTERN.search(candidate):
            break
        if re.search(r"[A-Za-z]{2}", candidate):
            authors.append(candidate)
    return authors


def extract_paper_info(pdf: Path):
    """Infer a paper's title and authors from its first page.

    Header and footer text is ignored. Extraction uses font size and affiliation
    markers as heuristics; overrides can correct uncertain results.

    Args:
        pdf: Source paper PDF.
    Returns:
        A tuple containing the inferred title and author names.
    Raises:
        ValueError: If the first page contains no usable text.
    """
    doc = pymupdf.open(pdf)
    try:
        first_page = doc.load_page(0)
        lines = _extract_lines(first_page)
        page_height = first_page.rect.height
        lines = [
            line
            for line in lines
            if 0.04 * page_height < line.y_position < 0.94 * page_height
        ]
        if not lines:
            raise ValueError("no text on page 1")
        title, title_size, title_end = _extract_title(lines)
        authors = _extract_authors(lines, title_end, title_size)
        if not title:
            title = (doc.metadata or {}).get("title", "")
        return title, authors
    finally:
        doc.close()


def load_overrides(path):
    """Read per-paper title and author overrides from CSV.

    Args:
        path: CSV file with ``filename``, ``title``, and ``authors`` columns.
    Returns:
        Mapping of source PDF filenames to their CSV rows. Missing files produce
        an empty mapping.
    """
    ov = {}
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ov[r["filename"].strip()] = r
    return ov


def _apply_paper_override(title, authors, override):
    """Replace extracted title or authors with non-empty override values.

    Args:
        title: Title inferred from the source PDF.
        authors: Author names inferred from the source PDF.
        override: CSV row for the paper, or ``None`` if there is no override.
    Returns:
        The resulting title and author list.
    """
    if not override:
        return title, authors
    title = override.get("title") or title
    if override.get("authors"):
        authors = [
            author.strip()
            for author in override["authors"].split(";")
            if author.strip()
        ]
    return title, authors


def collect_papers(config):
    """Discover source PDFs and collect page, title, and author metadata.

    Args:
        config: Loaded application configuration.
    Returns:
        Paper records ordered by filename, including each paper's starting page.

    Raises:
        SystemExit: If the configured paper directory contains no matching PDFs.
    """
    paper_config = config["papers"]
    paper_dir = resolve_path(config, paper_config["dir"])
    files = sorted(
        paper_dir.glob(paper_config.get("glob", "*.pdf")),
        key=lambda path: path.name.lower(),
    )
    if not files:
        sys.exit(f"No PDFs found in {paper_dir}")

    overrides = load_overrides(resolve_path(config, paper_config["overrides_csv"]))
    papers = []
    start_page = paper_config.get("first_page_number", 1)
    for paper_file in files:
        page_count = len(PdfReader(str(paper_file)).pages)
        title, authors = extract_paper_info(paper_file)
        title, authors = _apply_paper_override(
            title, authors, overrides.get(paper_file.name)
        )
        flag = "" if (title and authors) else "  <-- CHECK (add to overrides.csv)"
        papers.append(
            {
                "file": paper_file,
                "title": title,
                "authors": authors,
                "start": start_page,
                "pages": page_count,
            }
        )
        print(
            f"[paper] p.{start_page:<4} {paper_file.name}: "
            f"{title!r} | {', '.join(authors)}{flag}"
        )
        start_page += page_count
    return papers


def is_font_installed(family):
    """Check whether Fontconfig can find a font family.

    Args:
        family: Font family name to query.
    Returns:
        ``True`` if ``fc-list`` reports a match; otherwise ``False``.
    """
    try:
        result = subprocess.run(
            ["fc-list", ":family=" + family, "family"],
            capture_output=True,
            text=True,
        )
        return bool(result.stdout.strip())
    except FileNotFoundError:
        return False

def build_font_command(cfg):
    """Build the fontspec command for the configured font or fallback.

    Args:
        cfg: Loaded application configuration.
    Returns:
        LaTeX command that selects the configured font.
    Raises:
        SystemExit: If no configured or allowed fallback font is available.
    """
    f = cfg["font"]
    fam = f["family"]
    if f.get("font_dir"):
        d = resolve_path(cfg, f["font_dir"]).resolve()
        fl = f["files"]
        if (d / fl["regular"]).exists():
            return (
                rf"\setmainfont[Path={d}/,Extension=,UprightFont={fl['regular']},"
                rf"BoldFont={fl['bold']},ItalicFont={fl['italic']},"
                rf"BoldItalicFont={fl['bolditalic']}]{{{fl['regular']}}}"
            )
        print(f"[font] {d} lacks {fl['regular']}", file=sys.stderr)
    if is_font_installed(fam):
        return rf"\setmainfont{{{fam}}}"
    msg = f"Font '{fam}' not installed"
    if not f.get("allow_fallback", True):
        sys.exit(msg + " and allow_fallback is false. Install it or set font.font_dir.")
    for fb in f.get("fallbacks", []):
        if is_font_installed(fb):
            print(f"[font] WARNING: {msg}; using metric-compatible '{fb}'. "
                  f"For true Times New Roman, set font.font_dir.", file=sys.stderr)
            return rf"\setmainfont{{{fb}}}"
    sys.exit(msg + " and no fallback available.")


def _build_document_preamble(config, font_command, engine):
    """Create the document class and package declarations for front matter.

    Args:
        config: Loaded application configuration.
        font_command: LaTeX font selection command, if required by the engine.
        engine: LaTeX engine name.
    Returns:
        LaTeX source lines for the document preamble.
    """
    font_packages = (
        r"\usepackage[T1]{fontenc}\usepackage[utf8]{inputenc}\usepackage{mathptmx}"
        if engine == "pdflatex"
        else r"\usepackage{fontspec}" + "\n" + font_command
    )
    font_size = config["font"].get("size_pt", 11)
    return [
        rf"\documentclass[{font_size}pt,{config.get('paper_size','a4paper')}]{{article}}",
        font_packages,
        r"\usepackage[margin=2.5cm]{geometry}",
        r"\usepackage{graphicx,array,microtype,multicol,needspace}",
        r"\pagestyle{empty}\setlength{\parindent}{0pt}\raggedright",
    ]


def _build_cover_page(config):
    """Render the conference cover as LaTeX source lines.

    Args:
        config: Loaded application configuration.
    Returns:
        LaTeX source lines for the cover page.
    """
    conference = config["conference"]
    lines = [
        r"\begin{document}",
        r"\thispagestyle{empty}\vspace*{1.5cm}\begin{center}",
    ]
    if conference.get("logo"):
        logo_path = resolve_path(config, conference["logo"]).resolve()
        lines.append(rf"\includegraphics[height=3cm]{{{logo_path}}}\\[1cm]")
    lines.extend(
        [
            rf"{{\fontsize{{34}}{{40}}\selectfont\bfseries {tex(conference['acronym'])}}}\\[0.8cm]",
            rf"{{\Huge\bfseries {tex(conference['name'])}}}\\[1.2cm]",
        ]
    )
    if conference.get("subtitle"):
        lines.append(rf"{{\LARGE\itshape {tex(conference['subtitle'])}}}\\[1.5cm]")

    location = tex(conference["location"])
    dates = conference["dates"].replace("&", r"\&")
    lines.extend([rf"{{\Large {location}}}\\[0.3cm]", rf"{{\Large {dates}}}", r"\vfill"])
    if conference.get("organization"):
        organization_names = r"\\".join(
            rf"{{\large {tex(name)}}}" for name in conference["organization"]
        )
        lines.append(
            r"{\large\textit{Organized by}}\\[0.2cm]"
            + organization_names
            + r"\\[0.8cm]"
        )
    if conference.get("sponsors"):
        sponsor_names = r"\\".join(
            rf"{{\large {tex(name)}}}" for name in conference["sponsors"]
        )
        lines.append(
            r"{\large\textit{Sponsored by}}\\[0.2cm]"
            + sponsor_names
            + r"\\[1cm]"
        )
    if conference.get("isbn"):
        lines.append(rf"{{\small ISBN {tex(conference['isbn'])}}}")
    lines.extend([r"\end{center}", r"\newpage"])
    return lines


def _build_committee_page(config, committees):
    """Render the configured committee heading and member lists.

    Args:
        config: Loaded application configuration.
        committees: Mapping of committee titles to member names.
    Returns:
        LaTeX source lines for the committee pages.
    """
    page_title = config["committees"].get(
        "page_title", f"{config['conference']['acronym']} Committees"
    )
    lines = [
        rf"{{\centering\Large\bfseries {tex(page_title)}\par}}\vspace{{0.6cm}}"
    ]
    for title, names in committees.items():
        lines.extend(
            [
                r"\Needspace{5\baselineskip}",
                rf"{{\large\bfseries {tex(title)}}}\par\smallskip",
                r"\small",
            ]
        )
        for name in names:
            lines.append(rf"\hangindent=1em\hangafter=1 {tex(name)}\par")
        lines.append(r"\normalsize\bigskip")
    lines.append(r"\newpage")
    return lines


def _build_table_of_contents(config, papers):
    """Render paper titles, authors, and starting page numbers.

    Args:
        config: Loaded application configuration.
        papers: Paper metadata records in proceedings order.
    Returns:
        LaTeX source lines for the table of contents.
    """
    lines = [
        rf"{{\centering\Large\bfseries {tex(config['papers']['toc_title'])}\par}}\vspace{{0.6cm}}"
    ]
    for paper in papers:
        authors = tex(", ".join(paper["authors"]))
        lines.extend(
            [
                rf"\noindent\hangindent=1em\hangafter=1 \textbf{{{tex(paper['title'])}}}"
                rf"\leaders\hbox to 0.6em{{\hss.\hss}}"
                rf"\hfill\hbox to 2em{{\hfill {paper['start']}}}\\[-0.1em]",
                rf"\hspace*{{1em}}\textit{{{authors}}}\par\medskip",
            ]
        )
    return lines


def build_tex(cfg, committees, papers, font_cmd, engine="pdflatex"):
    """Assemble complete LaTeX source for the proceedings front matter.

    Args:
        cfg: Loaded application configuration.
        committees: Mapping of committee titles to member names.
        papers: Paper metadata records in proceedings order.
        font_cmd: LaTeX command selecting the font.
        engine: LaTeX engine used to compile the document.
    Returns:
        Complete LaTeX source as a string.
    """
    lines = _build_document_preamble(cfg, font_cmd, engine)
    lines.extend(_build_cover_page(cfg))
    lines.extend(_build_committee_page(cfg, committees))
    lines.extend(_build_table_of_contents(cfg, papers))
    lines.append(r"\end{document}")
    return "\n".join(lines)


def typeset_front_matter(cfg, committees, papers, workdir):
    """Write and compile the front matter in the configured work directory.

    Args:
        cfg: Loaded application configuration.
        committees: Mapping of committee titles to member names.
        papers: Paper metadata records in proceedings order.
        workdir: Directory for the generated TeX source and PDF.
    Returns:
        Path to the compiled front-matter PDF.
    Raises:
        SystemExit: If the configured LaTeX engine exits unsuccessfully.
    """
    engine = cfg.get("engine", "xelatex")
    font_cmd = "" if engine == "pdflatex" else build_font_command(cfg)
    workdir.mkdir(parents=True, exist_ok=True)
    src = workdir / "front.tex"
    src.write_text(build_tex(cfg, committees, papers, font_cmd, engine), encoding="utf-8")
    result = subprocess.run(
        [engine, "-interaction=nonstopmode", "-halt-on-error", src.name],
        cwd=workdir,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        output = "\n".join(
            f"{stream_name}:\n{stream[-2500:]}"
            for stream_name, stream in (
                ("stdout", result.stdout),
                ("stderr", result.stderr),
            )
            if stream
        )
        sys.exit(f"{engine} failed (exit code {result.returncode}):\n{output}")
    return workdir / "front.pdf"

def find_toc_page(front, toc_title):
    """Find the front-matter page containing the table-of-contents heading.

    Args:
        front: Compiled front-matter PDF path.
        toc_title: Heading text configured for the table of contents.
    Returns:
        Zero-based page index, defaulting to index 2 if the heading is not found.
    """
    doc = pymupdf.open(front)
    try:
        for i in range(1, doc.page_count):
            if doc[i].search_for(toc_title):
                return i
    finally:
        doc.close()
    return 2


def merge_proceedings(cfg, front, papers, out):
    """Combine front matter and papers, then add bookmarks and TOC links.

    Args:
        cfg: Loaded application configuration.
        front: Compiled front-matter PDF path.
        papers: Paper metadata records in proceedings order.
        out: Destination PDF path.
    Returns:
        Number of front-matter pages in the merged document.
    """
    toc_page = find_toc_page(front, cfg["papers"]["toc_title"])
    writer = PdfWriter()
    front_reader = PdfReader(str(front))
    for page in front_reader.pages:
        writer.add_page(page)
    bookmark_targets = [("Cover", 0)]
    if len(front_reader.pages) > 1:
        bookmark_targets.append(("Committees", 1))
    if len(front_reader.pages) > 2:
        bookmark_targets.append(("Table of Contents", toc_page))

    next_page_index = len(front_reader.pages)
    paper_entries = []
    for paper in papers:
        paper_entries.append((paper, next_page_index))
        for page in PdfReader(str(paper["file"])).pages:
            writer.add_page(page)
        next_page_index += paper["pages"]

    if cfg["output"].get("bookmarks", True):
        for title, page_index in bookmark_targets:
            writer.add_outline_item(title, page_index)
        for paper, page_index in paper_entries:
            writer.add_outline_item(
                f"p.{paper['start']}  {paper['title'][:90]}", page_index
            )
    writer.add_metadata(
        {
            "/Title": (
                f"{cfg['conference']['acronym']} "
                f"{cfg['conference'].get('subtitle', 'Proceedings')}"
            )
        }
    )
    with open(out, "wb") as f:
        writer.write(f)
    add_toc_links(
        out,
        n_front=len(front_reader.pages),
        entries=paper_entries,
        first_toc_page=toc_page,
    )
    return len(front_reader.pages)


def _save_pdf_document(doc, out):
    """Save a modified PDF through a temporary file before replacing the output.

    Args:
        doc: Open PyMuPDF document to save and close.
        out: Destination PDF path.
    """
    tmp = Path(str(out) + ".tmp")
    try:
        doc.save(tmp, garbage=3, deflate=True)
    finally:
        doc.close()
    tmp.replace(out)


def add_toc_links(out, n_front, entries, first_toc_page=2, key_chars=40):
    """Add links from matching table-of-contents titles to paper pages.

    Args:
        out: Merged proceedings PDF to update.
        n_front: Number of front-matter pages.
        entries: Pairs of paper records and their zero-based PDF page indexes.
        first_toc_page: Zero-based page index where TOC search begins.
        key_chars: Maximum title-prefix length used to find each TOC entry.
    """
    doc = pymupdf.open(out)
    used_positions, missing_papers = set(), []
    for paper, target_page in entries:
        title_prefix = re.sub(r"\s+", " ", paper["title"]).strip()[:key_chars]
        link_added = False
        for page_index in range(first_toc_page, n_front):
            page = doc[page_index]
            for rect in page.search_for(title_prefix):
                position = (page_index, round(rect.y0))
                if position in used_positions:
                    continue
                used_positions.add(position)
                link_area = pymupdf.Rect(
                    page.rect.x0 + 40,
                    rect.y0 - 1,
                    page.rect.x1 - 40,
                    rect.y1 + (rect.y1 - rect.y0) * 1.3,
                )
                page.insert_link(
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "from": link_area,
                        "page": target_page,
                        "to": pymupdf.Point(0, 36),
                    }
                )
                link_added = True
                break
            if link_added:
                break
        if not link_added:
            missing_papers.append(paper["file"].name)
    if missing_papers:
        print(
            "[toc-links] WARNING: no link for: " + ", ".join(missing_papers),
            file=sys.stderr,
        )
    _save_pdf_document(doc, out)


def stamp_page_numbers(cfg, out, front_page_count):
    """Add centered page numbers to paper pages, leaving front matter unnumbered.

    Page numbers use PyMuPDF's built-in Times-Roman font (``tiro``).

    Args:
        cfg: Loaded application configuration.
        out: Merged proceedings PDF to update.
        front_page_count: Number of pages to skip before numbering papers.
    """
    pn = cfg.get("page_numbers", {})
    if not pn.get("enabled", True):
        return
    doc = pymupdf.open(out)
    size = pn.get("size_pt", 10)
    font = "tiro"
    bottom = pn.get("bottom_mm", 12) * 72 / 25.4
    first = cfg["papers"].get("first_page_number", 1)
    for page_index in range(front_page_count, doc.page_count):
        page_number = str(first + page_index - front_page_count)
        text_width = pymupdf.get_text_length(
            page_number, fontname=font, fontsize=size
        )
        page_rect = doc[page_index].rect
        position = pymupdf.Point(
            (page_rect.x0 + page_rect.x1) / 2 - text_width / 2,
            page_rect.y1 - bottom,
        )
        doc[page_index].insert_text(
            position,
            page_number,
            fontname=font,
            fontsize=size,
            color=(0, 0, 0),
        )
    _save_pdf_document(doc, out)


def main():
    """Parse command-line options and run the proceedings build."""
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--config", default="config.yaml")
    ap.add_argument("--report", action="store_true", help="only extract and print titles/authors")
    args = ap.parse_args()
    config = load_config(args.config)
    papers = collect_papers(config)
    if args.report:
        return
    committees = get_committees(config)
    workdir = resolve_path(config, config["output"]["workdir"])
    front = typeset_front_matter(config, committees, papers, workdir)
    output_path = resolve_path(config, config["output"]["file"])
    front_page_count = merge_proceedings(config, front, papers, output_path)
    stamp_page_numbers(config, output_path, front_page_count)
    paper_page_count = sum(paper["pages"] for paper in papers)
    print(
        f"[done] {output_path}  "
        f"({front_page_count} front pages + {paper_page_count} paper pages)"
    )

if __name__ == "__main__":
    main()
