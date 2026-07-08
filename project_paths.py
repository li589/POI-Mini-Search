import sys
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parent
RUNTIME_ROOT = Path(getattr(sys, "_MEIPASS", str(SOURCE_ROOT)))


def source_path(*parts: str) -> Path:
    return SOURCE_ROOT.joinpath(*parts)


def runtime_path(*parts: str) -> Path:
    return RUNTIME_ROOT.joinpath(*parts)


def data_path(*parts: str) -> Path:
    return runtime_path("data", *parts)


def icon_path(filename: str) -> Path:
    return runtime_path("resources", "icons", filename)


def browser_frontend_path(*parts: str) -> Path:
    return runtime_path("components", "browser", "frontend", *parts)


def browser_runtime_path(*parts: str) -> Path:
    return runtime_path("components", "browser", "runtime", *parts)


def user_config_path(*parts: str) -> Path:
    config_dir = Path.home() / ".poi_mini_search"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir.joinpath(*parts)


def collect_data_entries(relative_dir: str) -> list[tuple[str, str]]:
    base_path = source_path(*Path(relative_dir).parts)
    if not base_path.exists():
        return []

    if base_path.is_file():
        destination = str(base_path.relative_to(SOURCE_ROOT).parent).replace("\\", "/")
        return [(str(base_path), destination)]

    entries: list[tuple[str, str]] = []
    for file_path in sorted(path for path in base_path.rglob("*") if path.is_file()):
        destination = str(file_path.relative_to(SOURCE_ROOT).parent).replace("\\", "/")
        entries.append((str(file_path), destination))
    return entries
