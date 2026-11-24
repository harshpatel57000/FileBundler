import os
from pathlib import Path

DEFAULT_IGNORE_DIRS = {
    ".git", ".github", ".gradle", ".idea", ".vscode", ".dart_tool",
    "build", "target", "node_modules", "__pycache__", "venv", ".venv",
    "bin", "obj", ".mvn", "ephemeral", "pods", ".pub-cache"
}

DEFAULT_IGNORE_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".bmp",
    ".mp4", ".mp3", ".wav", ".pdf", ".zip", ".tar", ".gz", ".rar", ".7z",
    ".exe", ".dll", ".so", ".dylib", ".jar", ".war", ".apk", ".aab",
    ".class", ".pyc", ".pyo", ".o", ".a", ".db", ".sqlite", ".sqlite3",
    ".ttf", ".otf", ".woff", ".woff2", ".eot", ".lock"
}

DEFAULT_IGNORE_FILES = {
    "package-lock.json", "yarn.lock", "pubspec.lock", "gradlew", "gradlew.bat"
}

AI_CORE_FILENAMES = {
    "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle",
    "pubspec.yaml", "package.json", "requirements.txt", "pyproject.toml",
    "dockerfile", "docker-compose.yml", "application.properties",
    "application.yml", "application.yaml", "main.dart", "main.py"
}

AI_CORE_EXTS = {
    ".java", ".kt", ".dart", ".py", ".ts", ".js", ".sql", ".yml", ".yaml", ".properties", ".xml"
}

AI_SKIP_DIR_KEYWORDS = {"test", "tests", "android", "ios", "web", "windows", "linux", "macos", "docs", "assets"}


def is_text_file(file_path: Path) -> bool:
    if file_path.suffix.lower() in DEFAULT_IGNORE_EXTS or file_path.name in DEFAULT_IGNORE_FILES:
        return False
    try:
        with open(file_path, "rb") as f:
            if b"\x00" in f.read(2048):
                return False
        return True
    except Exception:
        return False


def is_ai_essential_file(full_path: Path, root: Path) -> bool:
    rel_parts = [p.lower() for p in full_path.relative_to(root).parts[:-1]]
    if any(part in AI_SKIP_DIR_KEYWORDS for part in rel_parts):
        return False

    name_lower = full_path.name.lower()
    if name_lower in AI_CORE_FILENAMES:
        return True

    if full_path.suffix.lower() in AI_CORE_EXTS:
        if name_lower.endswith(("test.java", "tests.java", "_test.dart", ".g.dart", ".freezed.dart")):
            return False
        return True

    return False


def scan_project_metrics(folder_path: str) -> dict:
    """
    Scans the project once and returns:
    - 'valid_files': list[Path]
    - 'skipped_count': int
    - 'file_stats': dict[Path, tuple[int, int]] -> (word_count, token_count)
    """
    root = Path(folder_path).resolve()
    valid_files = []
    skipped_count = 0
    file_stats = {}

    for dirpath, dirnames, filenames in os.walk(root):
        ignored_here = [d for d in dirnames if d in DEFAULT_IGNORE_DIRS]
        skipped_count += len(ignored_here)
        dirnames[:] = sorted([d for d in dirnames if d not in DEFAULT_IGNORE_DIRS])
        filenames.sort()

        for fname in filenames:
            fpath = Path(dirpath) / fname
            if not is_text_file(fpath):
                skipped_count += 1
                continue
            try:
                text = fpath.read_text(encoding="utf-8", errors="replace")
                words = len(text.split())
                tokens = max(1, len(text) // 4) if text else 0
                valid_files.append(fpath)
                file_stats[fpath] = (words, tokens)
            except Exception:
                skipped_count += 1

    return {
        "valid_files": valid_files,
        "skipped_count": skipped_count,
        "file_stats": file_stats
    }


def generate_tree_from_files(root: Path, selected_files: list[Path]) -> str:
    tree_dict = {}
    for fpath in selected_files:
        parts = fpath.relative_to(root).parts
        curr = tree_dict
        for part in parts[:-1]:
            curr = curr.setdefault(part, {})
        curr[parts[-1]] = None

    lines = [f"{root.name}/"]

    def _render(node: dict, prefix: str = ""):
        keys = sorted(node.keys(), key=lambda k: (node[k] is None, k.lower()))
        for idx, key in enumerate(keys):
            is_last = idx == len(keys) - 1
            connector = "└── " if is_last else "├── "
            is_dir = node[key] is not None
            lines.append(f"{prefix}{connector}{key}{'/' if is_dir else ''}")
            if is_dir:
                _render(node[key], prefix + ("    " if is_last else "│   "))

    _render(tree_dict)
    return "\n".join(lines)


def bundle_selected_files(folder_path: str, selected_files: list[Path], mode_label: str = "All Data") -> dict:
    root = Path(folder_path).resolve()
    selected_files = sorted(selected_files, key=lambda p: p.relative_to(root).as_posix().lower())

    tree_str = generate_tree_from_files(root, selected_files)
    sections = [
        f"# PROJECT: {root.name} ({mode_label})",
        f"**Included Files:** {len(selected_files)}\n",
        "## FILE STRUCTURE",
        "```text",
        tree_str,
        "```",
        "\n## CODE\n"
    ]

    for full_path in selected_files:
        rel_path = full_path.relative_to(root).as_posix()
        try:
            code_text = full_path.read_text(encoding="utf-8", errors="replace")
            ext_label = full_path.suffix.lstrip(".") or "text"
            sections.append(f"### `{rel_path}`")
            sections.append(f"```{ext_label}")
            sections.append(code_text.rstrip())
            sections.append("```\n")
        except Exception:
            continue

    final_output = "\n".join(sections)
    total_words = len(final_output.split())
    total_tokens = len(final_output) // 4

    return {
        "content": final_output,
        "included_count": len(selected_files),
        "total_words": total_words,
        "total_tokens": total_tokens
    }