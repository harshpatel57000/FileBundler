import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

try:
    from markitdown import MarkItDown
    _MD_CONVERTER = MarkItDown()
except Exception:
    _MD_CONVERTER = None

try:
    import fitz  # PyMuPDF
except Exception:
    fitz = None

try:
    from rapidocr_onnxruntime import RapidOCR
    _OCR_ENGINE = RapidOCR()
except Exception:
    _OCR_ENGINE = None


DEFAULT_IGNORE_DIRS = {
    ".git", ".github", ".gradle", ".idea", ".vscode", ".dart_tool",
    "build", "target", "node_modules", "__pycache__", "venv", ".venv",
    "bin", "obj", ".mvn", "ephemeral", "pods", ".pub-cache"
}

DOC_EXTS = {".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".epub"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}

DEFAULT_IGNORE_EXTS = {
    ".gif", ".ico", ".svg",
    ".mp4", ".mp3", ".wav", ".zip", ".tar", ".gz", ".rar", ".7z",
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
    ".java", ".kt", ".dart", ".py", ".ts", ".js", ".sql",
    ".yml", ".yaml", ".properties", ".xml", ".pdf", ".docx", ".md"
}

AI_SKIP_DIR_KEYWORDS = {"test", "tests", "android", "ios", "web", "windows", "linux", "macos", "assets"}


def is_github_url(text: str) -> bool:
    return bool(re.match(r"^https?://(www\.)?github\.com/[^/]+/[^/]+", text.strip(), re.IGNORECASE))


def parse_github_url(url: str) -> tuple[str, str, str | None]:
    clean = url.strip().rstrip("/")
    match = re.match(
        r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+?)(?:\.git)?(?:/tree/([^/]+))?(?:/.*)?$",
        clean,
        re.IGNORECASE
    )
    if not match:
        raise ValueError("Invalid GitHub repository URL format.")
    return match.group(1), match.group(2), match.group(3)


def download_github_repo(url: str, github_token: str = "") -> tuple[Path, Path, str]:
    """
    Downloads a GitHub repository ZIP using codeload.github.com first
    (avoids api.github.com shared-IP 403 rate limits on Render/cloud hosts),
    with automatic fallback to GitHub's zipball API for custom default branches.
    """
    owner, repo, branch = parse_github_url(url)

    temp_dir = Path(tempfile.mkdtemp(prefix="filebundler_gh_"))
    zip_path = temp_dir / "repo.zip"

    token = github_token.strip() or os.environ.get("GITHUB_TOKEN", "").strip()
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FileBundler/1.0",
    }
    if token:
        base_headers["Authorization"] = f"Bearer {token}"

    # Build candidate download URLs (codeload avoids the 60 req/hr API rate limit)
    candidate_urls: list[tuple[str, dict]] = []
    if branch:
        candidate_urls.append(
            (f"https://codeload.github.com/{owner}/{repo}/zip/refs/heads/{branch}", base_headers)
        )
        candidate_urls.append(
            (f"https://codeload.github.com/{owner}/{repo}/zip/refs/tags/{branch}", base_headers)
        )
    else:
        for b in ("main", "master"):
            candidate_urls.append(
                (f"https://codeload.github.com/{owner}/{repo}/zip/refs/heads/{b}", base_headers)
            )

    # Final fallback: official API zipball (resolves custom default branches)
    api_headers = {**base_headers, "Accept": "application/vnd.github+json"}
    api_zip_url = f"https://api.github.com/repos/{owner}/{repo}/zipball" + (f"/{branch}" if branch else "")
    candidate_urls.append((api_zip_url, api_headers))

    downloaded = False
    last_error = "Repository not found."

    for target_url, req_headers in candidate_urls:
        req = urllib.request.Request(target_url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=35) as resp, open(zip_path, "wb") as out_file:
                shutil.copyfileobj(resp, out_file)
            downloaded = True
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                last_error = f"Repository '{owner}/{repo}' not found (404). Make sure it is Public."
                continue
            if e.code == 403:
                last_error = (
                    "GitHub rate limit exceeded (HTTP 403). "
                    "Add a free GITHUB_TOKEN environment variable in Render Settings for 5,000 req/hr."
                )
                continue
            last_error = f"GitHub HTTP Error {e.code}: {e.reason}"
        except Exception as e:
            last_error = f"Failed to download from GitHub: {e}"

    if not downloaded:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RuntimeError(last_error)

    extract_dir = temp_dir / "extracted"
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    subfolders = [p for p in extract_dir.iterdir() if p.is_dir()]
    repo_root = subfolders[0] if subfolders else extract_dir
    return repo_root, temp_dir, f"{owner}/{repo}"


def is_supported_file(file_path: Path) -> bool:
    ext = file_path.suffix.lower()
    if ext in DEFAULT_IGNORE_EXTS or file_path.name in DEFAULT_IGNORE_FILES:
        return False
    if ext in DOC_EXTS or ext in IMAGE_EXTS:
        return True
    try:
        with open(file_path, "rb") as f:
            if b"\x00" in f.read(2048):
                return False
        return True
    except Exception:
        return False


def extract_ai_readable_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()

    if ext == ".pdf":
        if fitz is not None:
            pages_out = []
            with fitz.open(file_path) as doc:
                for idx, page in enumerate(doc, start=1):
                    txt = page.get_text("text").strip()
                    if txt:
                        pages_out.append(f"#### Page {idx}\n{txt}")
            if pages_out:
                return "\n\n".join(pages_out)
        if _MD_CONVERTER is not None:
            res = _MD_CONVERTER.convert(str(file_path))
            return res.text_content or ""
        return "[PDF support requires: pip install pymupdf markitdown]"

    if ext in DOC_EXTS:
        if _MD_CONVERTER is not None:
            res = _MD_CONVERTER.convert(str(file_path))
            return res.text_content or ""
        return f"[{ext} conversion requires: pip install markitdown[all]]"

    if ext in IMAGE_EXTS:
        if _OCR_ENGINE is not None:
            result, _ = _OCR_ENGINE(str(file_path))
            if result:
                lines = [item[1] for item in result if len(item) >= 2]
                return "\n".join(lines)
            return "[No readable text detected in image]"
        if _MD_CONVERTER is not None:
            res = _MD_CONVERTER.convert(str(file_path))
            return res.text_content or ""
        return "[Image OCR requires: pip install rapidocr-onnxruntime]"

    return file_path.read_text(encoding="utf-8", errors="replace")


def is_ai_essential_file(full_path: Path, root: Path) -> bool:
    if full_path == root:
        return True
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


def scan_project_metrics(target_path: str, include_images: bool = True) -> dict:
    target = Path(target_path).resolve()
    valid_files = []
    skipped_count = 0
    file_stats = {}
    text_cache = {}

    if target.is_file():
        if is_supported_file(target):
            text = extract_ai_readable_text(target)
            words = len(text.split())
            tokens = max(1, len(text) // 4) if text else 0
            valid_files.append(target)
            file_stats[target] = (words, tokens)
            text_cache[target] = text
        else:
            skipped_count = 1
        return {
            "valid_files": valid_files,
            "skipped_count": skipped_count,
            "file_stats": file_stats,
            "text_cache": text_cache
        }

    for dirpath, dirnames, filenames in os.walk(target):
        ignored_here = [d for d in dirnames if d in DEFAULT_IGNORE_DIRS]
        skipped_count += len(ignored_here)
        dirnames[:] = sorted([d for d in dirnames if d not in DEFAULT_IGNORE_DIRS])
        filenames.sort()

        for fname in filenames:
            fpath = Path(dirpath) / fname
            if not include_images and fpath.suffix.lower() in IMAGE_EXTS:
                skipped_count += 1
                continue
            if not is_supported_file(fpath):
                skipped_count += 1
                continue
            try:
                text = extract_ai_readable_text(fpath)
                words = len(text.split())
                tokens = max(1, len(text) // 4) if text else 0
                valid_files.append(fpath)
                file_stats[fpath] = (words, tokens)
                text_cache[fpath] = text
            except Exception:
                skipped_count += 1

    return {
        "valid_files": valid_files,
        "skipped_count": skipped_count,
        "file_stats": file_stats,
        "text_cache": text_cache
    }


def generate_tree_from_files(root: Path, selected_files: list[Path], display_root_name: str | None = None) -> str:
    if root.is_file():
        return display_root_name or root.name

    tree_dict = {}
    for fpath in selected_files:
        parts = fpath.relative_to(root).parts
        curr = tree_dict
        for part in parts[:-1]:
            curr = curr.setdefault(part, {})
        curr[parts[-1]] = None

    root_label = display_root_name or root.name
    lines = [f"{root_label}/"]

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


def bundle_selected_files(
    target_path: str,
    selected_files: list[Path],
    mode_label: str = "All Data",
    display_root_name: str | None = None,
    text_cache: dict[Path, str] | None = None
) -> dict:
    root = Path(target_path).resolve()
    cache = text_cache or {}

    if root.is_file():
        selected_files = [root]
    else:
        selected_files = sorted(selected_files, key=lambda p: p.relative_to(root).as_posix().lower())

    project_title = display_root_name or root.name
    tree_str = generate_tree_from_files(root, selected_files, display_root_name=project_title)

    sections = [
        f"# FILEBUNDLER EXPORT: {project_title} ({mode_label})",
        f"**Included Files:** {len(selected_files)}\n",
        "## STRUCTURE",
        "```text",
        tree_str,
        "```",
        "\n## AI-READABLE CONTENT\n"
    ]

    for full_path in selected_files:
        rel_path = full_path.name if root.is_file() else full_path.relative_to(root).as_posix()
        try:
            content_text = cache[full_path] if full_path in cache else extract_ai_readable_text(full_path)
            ext = full_path.suffix.lower()
            if ext in DOC_EXTS or ext in IMAGE_EXTS:
                sections.append(f"### 📄 `{rel_path}` (Converted to AI Markdown)")
                sections.append(content_text.strip())
                sections.append("\n---\n")
            else:
                ext_label = full_path.suffix.lstrip(".") or "text"
                sections.append(f"### `{rel_path}`")
                sections.append(f"```{ext_label}")
                sections.append(content_text.rstrip())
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


def build_rag_chunks_json(
    target_path: str,
    selected_files: list[Path],
    text_cache: dict[Path, str] | None = None,
    chunk_words: int = 450,
    overlap_words: int = 50
) -> str:
    root = Path(target_path).resolve()
    cache = text_cache or {}
    records = []
    chunk_id = 1

    for full_path in selected_files:
        rel_path = full_path.name if root.is_file() else full_path.relative_to(root).as_posix()
        raw_text = cache[full_path] if full_path in cache else extract_ai_readable_text(full_path)
        words = raw_text.split()
        if not words:
            continue

        step = max(1, chunk_words - overlap_words)
        for start in range(0, len(words), step):
            slice_words = words[start:start + chunk_words]
            chunk_text = " ".join(slice_words)
            records.append({
                "id": f"chunk_{chunk_id:05d}",
                "source": rel_path,
                "file_type": full_path.suffix.lower() or ".txt",
                "word_count": len(slice_words),
                "est_tokens": len(chunk_text) // 4,
                "text": chunk_text
            })
            chunk_id += 1
            if start + chunk_words >= len(words):
                break

    return json.dumps(records, indent=2, ensure_ascii=False)

def export_selected_to_folder(
    target_path: str,
    selected_files: list[Path],
    destination_dir: str,
    folder_name: str
) -> tuple[Path, int]:
    """
    Copies all selected files from the loaded GitHub repo or source folder
    into a clean, real local folder preserving exact subfolder paths.
    Returns (created_folder_path, copied_file_count).
    """
    root = Path(target_path).resolve()
    safe_folder = re.sub(r'[<>:"/\\|?*]+', "_", folder_name).strip() or "Exported_Project"
    out_root = Path(destination_dir).resolve() / safe_folder
    out_root.mkdir(parents=True, exist_ok=True)

    copied = 0
    if root.is_file():
        shutil.copy2(root, out_root / root.name)
        return out_root, 1

    for src_file in selected_files:
        if not src_file.exists() or not src_file.is_file():
            continue
        rel_path = src_file.relative_to(root)
        dest_file = out_root / rel_path
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dest_file)
        copied += 1

    return out_root, copied


def unbundle_markdown_to_folder(markdown_text: str, destination_dir: str, project_name: str = "Unbundled_Project") -> tuple[Path, int]:
    """
    Parses a FileBundler Markdown export (### `path/to/file.ext` + fenced code block)
    and reconstructs every subfolder and source file on disk.
    Returns (created_folder_path, files_created_count).
    """
    safe_folder = re.sub(r'[<>:"/\\|?*]+', "_", project_name).strip() or "Unbundled_Project"
    out_root = Path(destination_dir).resolve() / safe_folder
    out_root.mkdir(parents=True, exist_ok=True)

    # Matches: ### `relative/path/file.ext` followed by ```lang ... ```
    pattern = re.compile(
        r"^###\s+`([^`]+)`\s*\r?\n```[^\r\n]*\r?\n(.*?)\r?\n```",
        re.MULTILINE | re.DOTALL
    )

    matches = pattern.findall(markdown_text)
    if not matches:
        raise ValueError(
            "No bundled file blocks (### `path/to/file` + code block) were found in the text."
        )

    created_count = 0
    for rel_str, code_body in matches:
        # Prevent path traversal outside out_root
        clean_rel = Path(rel_str.strip().lstrip("/\\"))
        dest_file = (out_root / clean_rel).resolve()
        if out_root not in dest_file.parents and dest_file != out_root:
            continue

        dest_file.parent.mkdir(parents=True, exist_ok=True)
        dest_file.write_text(code_body + "\n", encoding="utf-8")
        created_count += 1

    return out_root, created_count