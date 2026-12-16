import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
INCLUDE_FILES = (
    "start.bat",
    "pack.bat",
    "requirements.txt",
    "config.json",
    "README.md",
    "使用说明.txt",
)
INCLUDE_DIRS = ("app", "templates", "static", "data", "extension")
SKIP_DIRS = {"__pycache__", "dist"}


def should_skip(relative: Path) -> bool:
    parts = relative.parts
    if any(part in SKIP_DIRS for part in parts):
        return True
    if len(parts) >= 2 and parts[0] == "data" and parts[1] in {"publish", "browsers"}:
        return True
    return relative.suffix.lower() == ".pyc"


def build_zip() -> Path:
    DIST.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    destination = DIST / f"工作台-{stamp}.zip"
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in INCLUDE_FILES:
            path = ROOT / name
            if not path.is_file():
                raise FileNotFoundError(f"缺少 {name}")
            archive.write(path, arcname=name)
        for folder in INCLUDE_DIRS:
            base = ROOT / folder
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if not path.is_file():
                    continue
                relative = path.relative_to(ROOT)
                if should_skip(relative):
                    continue
                archive.write(path, arcname=relative.as_posix())
    return destination


def main() -> None:
    destination = build_zip()
    print(destination)


if __name__ == "__main__":
    main()
