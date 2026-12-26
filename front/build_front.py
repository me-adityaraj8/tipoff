"""Makes the front page: Tipoff's landing page as plain files, for a host that never sleeps.

Free hosts put Tipoff to sleep, and whoever comes next gets an error page from the host. This page is always
up, and wakes Tipoff while people read. .github/workflows/front.yml puts it on GitHub Pages.

    TIPOFF_ADDRESS=https://tipoff.example.com python front/build_front.py site
"""

import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
STATIC = HERE.parent / "src" / "tipoff" / "static"


def build(folder: Path, app: str, accounts: bool = False, trips: bool = False) -> None:
    """Fills the folder. `app` is where Tipoff itself runs. The rest is what web.py tells the landing page."""
    app = app.rstrip("/")
    root = '<html lang="en">'
    if accounts:
        root = (
            '<html lang="en" data-accounts>' if trips else '<html lang="en" data-accounts data-products-only>'
        )
    rules = (
        f"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' {app}; "
        "base-uri 'none'; form-action 'none'"
    )
    page = (STATIC / "landing.html").read_text()
    page = page.replace('<html lang="en">', root, 1)
    page = page.replace(
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{rules}">\n'
        f'<meta name="app" content="{app}">',
        1,
    )
    page = page.replace("</head>", '<script src="/static/wake.js" defer></script>\n</head>', 1)
    page = page.replace('"/static/', '"static/').replace('href="/"', 'href="./"')
    page = re.sub(r'href="/(\w+)"', rf'href="{app}/\1"', page)

    (folder / "static").mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page)
    for name in set(re.findall(r'"static/([^"]+)"', page)) - {"wake.js"}:
        shutil.copy(STATIC / name, folder / "static" / name)
    shutil.copy(HERE / "wake.js", folder / "static" / "wake.js")


if __name__ == "__main__":
    build(
        Path(sys.argv[1]),
        os.environ["TIPOFF_ADDRESS"],
        accounts=os.environ.get("TIPOFF_ACCOUNTS") == "true",
        trips=os.environ.get("TIPOFF_TRIPS") == "true",
    )
