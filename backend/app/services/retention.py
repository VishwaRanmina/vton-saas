import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from app.core.config import settings


def local_result_path(
    result_url: str,
    *,
    results_dir: str | Path | None = None,
    public_base_url: str | None = None,
) -> Path | None:
    """Resolve URLs served by this API to a safe direct child of RESULTS_DIR."""
    root = Path(results_dir or settings.RESULTS_DIR).resolve()
    base = urlsplit(public_base_url or settings.PUBLIC_BASE_URL)
    parsed = urlsplit(result_url)
    if parsed.netloc and (
        parsed.hostname != base.hostname or parsed.port != base.port
    ):
        return None
    if not parsed.path.startswith("/results/"):
        return None

    relative = Path(unquote(parsed.path.removeprefix("/results/")))
    if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
        return None
    candidate = (root / relative).resolve()
    return candidate if candidate != root and root in candidate.parents else None


def cleanup_expired_result_files(
    results_dir: str | Path,
    retention_minutes: int,
    *,
    now: float | None = None,
) -> int:
    """Delete old regular result files without following symlinks."""
    root = Path(results_dir)
    if not root.is_dir():
        return 0
    cutoff = (time.time() if now is None else now) - retention_minutes * 60
    deleted = 0
    for entry in root.rglob("*"):
        try:
            if (
                entry.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                and entry.is_file()
                and not entry.is_symlink()
                and entry.stat().st_mtime <= cutoff
            ):
                entry.unlink()
                deleted += 1
        except FileNotFoundError:
            continue
        except OSError:
            continue
    return deleted
