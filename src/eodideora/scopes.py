from pathlib import Path


def suggested_scopes(home: Path | None = None) -> tuple[Path, ...]:
    root = (home or Path.home()).resolve()
    candidates = (root / "Documents", root / "Downloads")
    return tuple(path for path in candidates if path.is_dir())
