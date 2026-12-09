# Proceedings Builder

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)

Build a conference proceedings volume as a single PDF. The builder typesets the front matter, then combines it with the original paper PDFs.

The generated volume contains:

1. A cover page with conference information.
2. Organizing Committee and Program Committee listings.
3. A Table of Contents with paper titles, authors, and starting page numbers.
4. The source papers in filename order, with optional printed page numbers.

PDF bookmarks and clickable Table of Contents entries are included when enabled in the configuration. Committee data is read from a configured local file.

## Prerequisites

- Python 3.9 or newer.
- A TeX distribution with the engine selected in the [`config.yaml`](config.yaml) file. The supplied configuration uses `pdflatex`.
- Read access to the configured paper and committee files, plus write access to the output file and LaTeX work directory.

Python packages are listed in [`requirements.txt`](requirements.txt). No network access is required to build the proceedings.

## Installation

From the project directory, create and activate a virtual environment, then install the dependencies:

```bash
python3 -m venv venv
source venv/bin/activate
python3 -m pip install -r requirements.txt
```

On Windows PowerShell, activate the environment with:

```bash
venv\Scripts\Activate.ps1
```

## Prepare the input files

### Paper PDFs

Place the paper PDFs in the directory configured by `papers.dir` in the [`config.yaml`](config.yaml) file. Matching files are sorted by filename, case-insensitively; use filename prefixes if a specific paper order is required.

### Committee YAML

This repository provides an example of a committee YAML file, set in `committees.local_file` in the [`config.yaml`](config.yaml) file. Paths are resolved relative to the directory containing the selected configuration file.

The file must map each displayed committee title to a list of member names. For example

```yaml
Organizing Committee:
  - "Member One, University"
  - "Member Two, Institute"
Program Committee:
  - "Member Three, University"
```

Names are displayed as written, so include affiliations in the file if they should appear in the proceedings.

### Optional metadata overrides

Run the report command to review extracted paper titles and authors:

```bash
python3 build_proceedings.py --report
```

To correct an entry, add a row to the CSV configured by `papers.overrides_csv`:

```csv
filename,title,authors
paper-01.pdf,Corrected paper title,Author One;Author Two
```

Use the exact PDF filename. Separate multiple authors with semicolons, and quote CSV fields that contain commas.

## Configuration

This repository provides an example [`config.yaml`](config.yaml) configuration file. Edit it or provide another file with `-c`.

The configuration file has the settings described below. All relative paths in the configuration are resolved relative to that YAML file.

| Setting | Purpose |
| :------ | :------ |
| `conference` | Cover text, optional logo, organization, sponsors, and ISBN. |
| `engine` | LaTeX engine: `pdflatex`, `xelatex`, or `lualatex`. |
| `font` | Font family, optional local font files, and fallback choices for XeLaTeX/LuaLaTeX. The supplied `pdflatex` configuration uses `mathptmx` instead. |
| `paper_size` | Page size, such as `a4paper` or `letterpaper`. |
| `committees.page_title` | Heading printed above the committee listings. |
| `committees.local_file` | Local YAML file containing committee member lists. |
| `papers.dir`, `papers.glob` | Directory and filename pattern used to find source PDFs. |
| `papers.overrides_csv` | Optional CSV for correcting extracted titles or authors. |
| `papers.toc_title` | Heading printed on the table-of-contents pages. |
| `papers.first_page_number` | Printed page number assigned to the first paper page. |
| `page_numbers` | Enable and position printed page numbers on paper pages. |
| `output.file` | Destination for the final proceedings PDF. It must already exist before running the builder. |
| `output.workdir` | Directory for LaTeX source and intermediate files. Prefer a local, non-synced directory. |
| `output.bookmarks` | Enable PDF bookmarks. |

## Run the builder

Activate the virtual environment, then run the commands below from the project directory.

Review the extracted paper metadata before building:

```bash
python3 build_proceedings.py --report
```

Build the PDF volume of the proceedings:

```bash
python3 build_proceedings.py
```

Use a different configuration file if desired:

```bash
python3 build_proceedings.py -c path/to/config.yaml
```

The final PDF is written to `output.file`; the command prints its path and the page counts when the build completes. Do not redirect standard output to the PDF path; rather, redirect logs to a separate `.log` file if desired.

## Troubleshooting

- **No PDFs found:** Check `papers.dir` and `papers.glob` in the selected configuration.
- **LaTeX engine not found:** Install the configured engine and verify that it is available on `PATH` (for example, run `pdflatex --version`).
- **LaTeX timeout or slow build:** Set `output.workdir` to a local directory outside cloud-synced storage.
- **Font unavailable:** With XeLaTeX or LuaLaTeX, install the configured font or set `font.font_dir` to a directory containing the configured font files. Allowed fallback fonts are used when available. With `pdflatex`, the `font` settings are ignored.

## AI assistance and responsibility

The proceedings builder code was produced with the assistance of Claude (Sonnet 5.5 model) and GitHub Copilot generative AI-based tools, under the direction, review, and validation of the project owner. The project owner remains fully responsible for the resulting artifacts and their content and has reviewed and tested them. Nevertheless, errors or potential inconsistencies may still exist.
