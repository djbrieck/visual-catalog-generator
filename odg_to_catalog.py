#!/usr/bin/env python3
"""
odg_to_catalog.py

Turn a LibreOffice Draw (.odg) file into a browsable "visual catalog":
a folder of HTML pages, one per page/slide of the .odg, each showing a
full-size image of that page, plus an overview page with a table of
contents and thumbnails -- in the same style as LibreOffice's own
Impress/Draw HTML export, but with a few things you get to control:

  - the output folder name
  - a shared CSS file, linked from every generated page via a relative path
  - the page <title>, e.g. base title "Sample Page Menu" on the overview
    page, and "Sample Page Menu - 1", "Sample Page Menu - 2", ... on the
    per-page files

Requires: LibreOffice (soffice) and poppler-utils (pdftoppm/pdfinfo) on
the PATH, plus Pillow (PIL) for image resizing.

USAGE
-----
    python3 odg_to_catalog.py INPUT.odg [options]

OPTIONS
-------
    --out-dir NAME        Output folder name (default: "<basename>VisualCatalog")
    --out-parent DIR       Parent directory the output folder is created in
                           (default: current directory)
    --title TEXT           Base title (default: "<basename>").
                           Overview page gets exactly this title.
                           Sub-pages get "TEXT - N".
    --css PATH             Relative path to a stylesheet to <link> from every
                           generated page (e.g. "../shared/catalog.css" or
                           "style.css"). Not copied for you -- see --css-file.
    --css-file PATH         A CSS file on disk to copy into the output folder
                           and link automatically (mutually exclusive with
                           relying on --css alone, but you can pass both if
                           you want the copied file placed at a subpath;
                           --css then names that subpath).
    --width PIXELS          Width of the full-size page images (default: 640)
    --thumb-width PIXELS    Thumbnail box width  (default: 256)
    --thumb-height PIXELS   Thumbnail box height (default: 192)
    --overview-name NAME    Filename for the overview page
                           (default: "<basename>.html")

EXAMPLE
-------
    python3 odg_to_catalog.py SampleMenu.odg \\
        --title "Sample Page Menu" \\
        --css style.css --css-file mystyles.css
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    print("This tool requires Pillow. Install it with: pip install Pillow", file=sys.stderr)
    sys.exit(1)


def run(cmd, **kw):
    result = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed: {' '.join(cmd)}\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
        )
    return result


def find_soffice():
    for name in ("soffice", "libreoffice"):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError(
        "Could not find LibreOffice (soffice/libreoffice) on PATH. "
        "Please install LibreOffice."
    )


def odg_to_pdf(odg_path: Path, workdir: Path) -> Path:
    soffice = find_soffice()
    # Use an isolated user profile dir so this can run even if another
    # LibreOffice instance is open, and so repeated runs don't collide.
    profile_dir = workdir / "lo_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    run([
        soffice, "--headless", "--norestore",
        f"-env:UserInstallation=file://{profile_dir}",
        "--convert-to", "pdf", "--outdir", str(workdir), str(odg_path),
    ])
    pdf_path = workdir / (odg_path.stem + ".pdf")
    if not pdf_path.exists():
        raise RuntimeError(f"Expected PDF at {pdf_path} but it wasn't created.")
    return pdf_path


def pdf_page_count(pdf_path: Path) -> int:
    result = run(["pdfinfo", str(pdf_path)])
    for line in result.stdout.splitlines():
        if line.startswith("Pages:"):
            return int(line.split(":", 1)[1].strip())
    raise RuntimeError("Could not determine page count from pdfinfo output.")


def rasterize_pages(pdf_path: Path, workdir: Path, width: int) -> list[Path]:
    """Render each PDF page to a PNG at the requested pixel width."""
    prefix = workdir / "page"
    # -rx/-ry control DPI, not final pixel size directly, so first render at
    # a decent flat resolution and then resize precisely with Pillow.
    run(["pdftoppm", "-png", "-r", "150", str(pdf_path), str(prefix)])
    pages = sorted(workdir.glob("page-*.png"))
    if not pages:
        # some poppler versions omit the dash+zero padding differently
        pages = sorted(workdir.glob("page*.png"))
    if not pages:
        raise RuntimeError("pdftoppm did not produce any page images.")

    out_paths = []
    for i, p in enumerate(pages):
        im = Image.open(p).convert("RGBA")
        w, h = im.size
        new_h = round(h * (width / w))
        im = im.resize((width, new_h), Image.LANCZOS)
        out_paths.append(im)
    return out_paths


def make_thumbnail(im: Image.Image, box_w: int, box_h: int) -> Image.Image:
    """Fit `im` inside a box_w x box_h canvas, preserving aspect ratio,
    centered on a white background (letterboxed) -- matching the look of
    the sample thumbnails, which are a fixed landscape box regardless of
    the source page's own aspect ratio."""
    src = im.copy()
    src.thumbnail((box_w, box_h), Image.LANCZOS)
    canvas = Image.new("RGBA", (box_w, box_h), (255, 255, 255, 255))
    x = (box_w - src.width) // 2
    y = (box_h - src.height) // 2
    canvas.paste(src, (x, y), src if src.mode == "RGBA" else None)
    return canvas


HTML_DOCTYPE = (
    '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN"\n'
    '     "http://www.w3.org/TR/html4/transitional.dtd">'
)


def css_link_tag(css_rel_path: str | None) -> str:
    if not css_rel_path:
        return ""
    return f'\n  <link rel="stylesheet" type="text/css" href="{css_rel_path}">'


def render_overview(title: str, css_rel_path: str | None, n_pages: int,
                     overview_filename: str, page_filenames: list[str],
                     thumb_filenames: list[str]) -> str:
    toc_links = "\n".join(
        f'<div align="left"><a href="{page_filenames[i]}">Page {i + 1}</a></div>'
        for i in range(n_pages)
    )
    thumb_links = "\n".join(
        f'<a href="{page_filenames[i]}"><img src="{thumb_filenames[i]}" '
        f'width="256" height="192" alt="Page {i + 1}"></a>'
        for i in range(n_pages)
    )
    return f"""{HTML_DOCTYPE}
<html>
<head>
  <meta HTTP-EQUIV=CONTENT-TYPE CONTENT="text/html; charset=utf-8">
  <title>{title}</title>{css_link_tag(css_rel_path)}
</head>
<body text="#000000" bgcolor="#FFFFFF" link="#1B6ACB" vlink="#15539E" alink="#1B6ACB">
<center>
<h2><a href="{page_filenames[0]}">Click here to start</a></h2>
</center>
<center><table width="90%"><tr>
<td valign="top" align="left" width="25%">
<h3>Table of contents</h3>{toc_links}
</td>
<td valign="top" align="left" width="75%">
{thumb_links}
</td></tr></table></center>
</body>
</html>"""


def render_page(title: str, css_rel_path: str | None, index: int, n_pages: int,
                 overview_filename: str, page_filenames: list[str],
                 img_filename: str) -> str:
    is_first = index == 0
    is_last = index == n_pages - 1

    def nav(label, target_index, disabled_label=None):
        if target_index is None or (disabled_label and (is_first or is_last)):
            return disabled_label if disabled_label else label
        return f'<a href="{page_filenames[target_index]}">{label}</a>'

    first_link = "First page" if is_first else f'<a href="{page_filenames[0]}">First page</a>'
    back_link = "Back" if is_first else f'<a href="{page_filenames[index - 1]}">Back</a>'
    continue_link = "Continue" if is_last else f'<a href="{page_filenames[index + 1]}">Continue</a>'
    last_link = "Last page" if is_last else f'<a href="{page_filenames[-1]}">Last page</a>'

    return f"""{HTML_DOCTYPE}
<html>
<head>
  <meta HTTP-EQUIV=CONTENT-TYPE CONTENT="text/html; charset=utf-8">
  <title>{title}</title>{css_link_tag(css_rel_path)}
</head>
<body text="#000000" bgcolor="#FFFFFF" link="#1B6ACB" vlink="#15539E" alink="#1B6ACB">
<center>
{first_link} {back_link} {continue_link} {last_link} <a href="{overview_filename}">Overview</a> </center><br>
<center><img src="{img_filename}" alt=""></center>
</body>
</html>"""


def build_catalog(odg_path: Path, out_dir: Path, title_base: str,
                   css_rel_path: str | None, css_file: Path | None,
                   width: int, thumb_w: int, thumb_h: int,
                   overview_name: str | None):
    if out_dir.exists():
        raise RuntimeError(
            f"Output folder already exists: {out_dir}\n"
            "Remove it or choose a different --out-dir / --out-parent."
        )
    out_dir.mkdir(parents=True)

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        print(f"Converting {odg_path.name} to PDF ...")
        pdf_path = odg_to_pdf(odg_path, workdir)

        n_pages = pdf_page_count(pdf_path)
        print(f"Found {n_pages} page(s). Rasterizing ...")
        images = rasterize_pages(pdf_path, workdir, width)

        page_filenames = [f"img{i}.html" for i in range(n_pages)]
        img_filenames = [f"img{i}.png" for i in range(n_pages)]
        thumb_filenames = [f"thumb{i}.png" for i in range(n_pages)]
        overview_filename = overview_name or f"{odg_path.stem}.html"

        for i, im in enumerate(images):
            im.save(out_dir / img_filenames[i])
            thumb = make_thumbnail(im, thumb_w, thumb_h)
            thumb.save(out_dir / thumb_filenames[i])

        if css_file:
            css_dest = out_dir / (css_rel_path if css_rel_path else css_file.name)
            css_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(css_file, css_dest)
            if not css_rel_path:
                css_rel_path = css_file.name

        # Overview page
        overview_html = render_overview(
            title_base, css_rel_path, n_pages, overview_filename,
            page_filenames, thumb_filenames,
        )
        (out_dir / overview_filename).write_text(overview_html, encoding="utf-8")

        # Per-page pages
        for i in range(n_pages):
            page_title = f"{title_base} - {i + 1}"
            page_html = render_page(
                page_title, css_rel_path, i, n_pages,
                overview_filename, page_filenames, img_filenames[i],
            )
            (out_dir / page_filenames[i]).write_text(page_html, encoding="utf-8")

        print(f"Done. Catalog written to: {out_dir}")
        print(f"Open {out_dir / overview_filename} in a browser to view it.")


def main():
    parser = argparse.ArgumentParser(
        description="Convert an .odg file into a browsable visual HTML catalog.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("odg", type=Path, help="Path to the input .odg file")
    parser.add_argument("--out-dir", type=str, default=None,
                         help='Output folder name (default: "<basename>VisualCatalog")')
    parser.add_argument("--out-parent", type=Path, default=Path("."),
                         help="Parent directory for the output folder (default: current dir)")
    parser.add_argument("--title", type=str, default=None,
                         help='Base title (default: "<basename>")')
    parser.add_argument("--css", type=str, default=None,
                         help="Relative path used in <link href=...> on every page")
    parser.add_argument("--css-file", type=Path, default=None,
                         help="A CSS file on disk to copy into the catalog and link automatically")
    parser.add_argument("--width", type=int, default=640, help="Full-size image width in px")
    parser.add_argument("--thumb-width", type=int, default=256, help="Thumbnail box width in px")
    parser.add_argument("--thumb-height", type=int, default=192, help="Thumbnail box height in px")
    parser.add_argument("--overview-name", type=str, default=None,
                         help='Filename for the overview page (default: "<basename>.html")')

    args = parser.parse_args()

    odg_path = args.odg.resolve()
    if not odg_path.exists():
        print(f"Input file not found: {odg_path}", file=sys.stderr)
        sys.exit(1)

    out_name = args.out_dir or f"{odg_path.stem}VisualCatalog"
    out_dir = (args.out_parent / out_name).resolve()
    title_base = args.title or odg_path.stem

    try:
        build_catalog(
            odg_path=odg_path,
            out_dir=out_dir,
            title_base=title_base,
            css_rel_path=args.css,
            css_file=args.css_file,
            width=args.width,
            thumb_w=args.thumb_width,
            thumb_h=args.thumb_height,
            overview_name=args.overview_name,
        )
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
