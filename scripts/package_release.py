"""Build a release zip with UTF-8 filenames and a checksum manifest."""

import hashlib
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE = [
    "src",
    "skills",
    "docs",
    "tests",
    "scripts",
    "examples",
    "README.md",
    "INSTALL.md",
    "LICENSE",
    "NOTICE.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "CHANGELOG.md",
    "CODE_OF_CONDUCT.md",
    "pyproject.toml",
    ".gitignore",
]
SKIP_PARTS = {"__pycache__", ".git", "dist", "build"}


def main() -> None:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    version = re.search(r'__version__ = "([^"]+)"',
                        (ROOT / "src/meis/__init__.py").read_text()).group(1)
    out = dist / f"MEIS-v{version}.zip"
    files: list[Path] = []
    for item in INCLUDE:
        p = ROOT / item
        if p.is_dir():
            files.extend(
                f
                for f in sorted(p.rglob("*"))
                if f.is_file() and not (set(f.parts) & SKIP_PARTS) and f.suffix != ".pyc"
            )
        elif p.exists():
            files.append(p)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            # zipfile sets the UTF-8 flag automatically for non-ASCII names.
            zf.write(f, f"MEIS-v{version}/{f.relative_to(ROOT)}")
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"{out}  sha256={digest}  files={len(files)}")


if __name__ == "__main__":
    main()
