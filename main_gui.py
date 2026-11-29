import json
import re
import shutil
import sys
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont, QColor, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QTextEdit, QLabel, QFileDialog, QMessageBox,
    QSplitter, QFrame, QStackedWidget, QComboBox, QCheckBox
)
from auth_manager import AuthManager
from bundler_core import (
    DEFAULT_IGNORE_DIRS, DOC_EXTS, IMAGE_EXTS,
    is_ai_essential_file, is_github_url, download_github_repo,
    scan_project_metrics, bundle_selected_files, build_rag_chunks_json
)
from video_extractor import (
    extract_from_video_url, extract_from_local_video, build_video_chunks_json
)
from chatgpt_extractor import (
    extract_chatgpt_share, build_chatgpt_chunks_json
)


# =====================================================================
# BACKGROUND WORKERS
# =====================================================================
class SourceLoadWorker(QThread):
    finished = Signal(object, object, str, dict)
    error = Signal(str)

    def __init__(self, source_input: str, is_github: bool):
        super().__init__()
        self.source_input = source_input
        self.is_github = is_github

    def run(self):
        try:
            if self.is_github:
                repo_root, temp_dir, display_name = download_github_repo(self.source_input)
                metrics = scan_project_metrics(str(repo_root))
                self.finished.emit(repo_root, temp_dir, display_name, metrics)
            else:
                target = Path(self.source_input).resolve()
                metrics = scan_project_metrics(str(target))
                self.finished.emit(target, None, target.name, metrics)
        except Exception as e:
            self.error.emit(str(e))


class VideoExtractWorker(QThread):
    finished = Signal(dict)
    error = Signal(str)

    def __init__(self, source: str, is_url: bool, model_size: str, include_timestamps: bool):
        super().__init__()
        self.source = source
        self.is_url = is_url
        self.model_size = model_size
        self.include_timestamps = include_timestamps

    def run(self):
        try:
            if self.is_url:
                result = extract_from_video_url(
                    self.source,
                    model_size=self.model_size,
                    include_timestamps=self.include_timestamps
                )
            else:
                result = extract_from_local_video(
                    self.source,
                    model_size=self.model_size,
                    include_timestamps=self.include_timestamps
                )
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class ChatGptFetchWorker(QThread):
    finished = Signal(dict)
    error = Signal(str)

    def __init__(self, url: str):
        super().__init__()
        self.url = url

    def run(self):
        try:
            res = extract_chatgpt_share(self.url)
            self.finished.emit(res)
        except Exception as e:
            self.error.emit(str(e))


# =====================================================================
# INTERACTIVE ASCII TREE WIDGET
# =====================================================================
class InteractiveAsciiTree(QTextEdit):
    def __init__(self, parent_window):
        super().__init__()
        self.parent_window = parent_window
        self.setReadOnly(True)
        self.setLineWrapMode(QTextEdit.NoWrap)
        self.setFont(QFont("Consolas", 10))
        self.setCursor(Qt.PointingHandCursor)

        self.all_rows: list[dict] = []
        self.visible_rows: list[dict] = []
        self.search_query: str = ""

    def _badge_for_file(self, path: Path) -> str:
        ext = path.suffix.lower()
        if ext == ".pdf":
            return " [PDF]"
        if ext in DOC_EXTS:
            return " [DOC]"
        if ext in IMAGE_EXTS:
            return " [OCR]"
        return ""

    def build_rows(
        self,
        root_path: Path,
        valid_files: list[Path],
        file_stats: dict[Path, tuple[int, int]],
        display_root_name: str | None = None
    ):
        self.all_rows.clear()
        self.visible_rows.clear()
        if not root_path:
            self.clear()
            return

        if root_path.is_file():
            fw, ft = file_stats.get(root_path, (0, 0))
            badge = self._badge_for_file(root_path)
            self.all_rows.append({
                "prefix": "",
                "name_label": f"{root_path.name}{badge}",
                "stats_label": f"  ({fw:,}w / {ft:,}t)",
                "path": root_path
            })
            self.visible_rows = list(self.all_rows)
            return

        folder_totals: dict[Path, list[int]] = {}
        for fpath, (w, t) in file_stats.items():
            for parent in fpath.parents:
                if root_path == parent or root_path in parent.parents:
                    totals = folder_totals.setdefault(parent, [0, 0])
                    totals[0] += w
                    totals[1] += t

        rw, rt = folder_totals.get(root_path, [0, 0])
        root_label = display_root_name or root_path.name
        self.all_rows.append({
            "prefix": "",
            "name_label": f"{root_label}/",
            "stats_label": f"  ({rw:,}w / {rt:,}t)",
            "path": root_path
        })

        def _walk(current_dir: Path, prefix: str = ""):
            try:
                entries = sorted(current_dir.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
            except PermissionError:
                return

            filtered = []
            for e in entries:
                if e.is_dir() and e.name not in DEFAULT_IGNORE_DIRS and e in folder_totals:
                    filtered.append(e)
                elif e.is_file() and e in file_stats:
                    filtered.append(e)

            for idx, entry in enumerate(filtered):
                is_last = idx == len(filtered) - 1
                connector = "└── " if is_last else "├── "
                if entry.is_dir():
                    fw, ft = folder_totals[entry]
                    self.all_rows.append({
                        "prefix": prefix + connector,
                        "name_label": f"{entry.name}/",
                        "stats_label": f"  ({fw:,}w / {ft:,}t)",
                        "path": entry
                    })
                    _walk(entry, prefix + ("    " if is_last else "│   "))
                else:
                    fw, ft = file_stats[entry]
                    badge = self._badge_for_file(entry)
                    self.all_rows.append({
                        "prefix": prefix + connector,
                        "name_label": f"{entry.name}{badge}",
                        "stats_label": f"  ({fw:,}w / {ft:,}t)",
                        "path": entry
                    })

        _walk(root_path)
        self.visible_rows = list(self.all_rows)

    def set_search_filter(self, query: str, selected_files: set[Path], selected_dirs: set[Path]):
        self.search_query = query.strip().lower()
        if not self.search_query:
            self.visible_rows = list(self.all_rows)
        else:
            matched_paths: set[Path] = set()
            for row in self.all_rows:
                p: Path = row["path"]
                if self.search_query in p.name.lower():
                    matched_paths.add(p)
                    for parent in p.parents:
                        matched_paths.add(parent)
            self.visible_rows = [r for r in self.all_rows if r["path"] in matched_paths]

        self.render_tree(selected_files, selected_dirs)

    def render_tree(self, selected_files: set[Path], selected_dirs: set[Path]):
        v_scroll = self.verticalScrollBar().value()
        h_scroll = self.horizontalScrollBar().value()

        self.clear()
        cursor = self.textCursor()

        tree_fmt = QTextCharFormat()
        tree_fmt.setForeground(QColor("#64748B"))

        normal_name_fmt = QTextCharFormat()
        normal_name_fmt.setForeground(QColor("#0F172A"))

        purple_name_fmt = QTextCharFormat()
        purple_name_fmt.setForeground(QColor("#7C3AED"))
        purple_name_fmt.setFontWeight(QFont.Bold)

        stats_fmt = QTextCharFormat()
        stats_fmt.setForeground(QColor("#94A3B8"))

        total_rows = len(self.visible_rows)
        for idx, row in enumerate(self.visible_rows):
            path: Path = row["path"]
            is_selected = (path in selected_dirs) if path.is_dir() else (path in selected_files)

            cursor.insertText(row["prefix"], tree_fmt)
            cursor.insertText(row["name_label"], purple_name_fmt if is_selected else normal_name_fmt)
            cursor.insertText(row["stats_label"], stats_fmt)

            if idx < total_rows - 1:
                cursor.insertBlock()

        self.verticalScrollBar().setValue(v_scroll)
        self.horizontalScrollBar().setValue(h_scroll)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            cursor = self.cursorForPosition(event.position().toPoint())
            line_num = cursor.blockNumber()
            if 0 <= line_num < len(self.visible_rows):
                clicked_path = self.visible_rows[line_num]["path"]
                self.parent_window.on_ascii_tree_clicked(clicked_path)


# =====================================================================
# PAGE 0: WELCOME / START PAGE
# =====================================================================
class WelcomePage(QWidget):
    go_login = Signal()
    go_signup = Signal()
    go_guest = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)

        card = QFrame()
        card.setObjectName("HeroCard")
        card.setFixedWidth(680)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(40, 38, 40, 38)
        card_layout.setSpacing(18)

        badge = QLabel("UNIVERSAL DATA-TO-AI STUDIO")
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(
            "background-color: #EFF6FF; color: #2563EB; font-weight: 700; "
            "font-size: 11px; padding: 6px 12px; border-radius: 12px;"
        )

        title = QLabel("Welcome to FileBundler")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 30px; font-weight: 800; color: #0F172A; background: transparent;")

        subtitle = QLabel(
            "Convert code repositories, GitHub links, PDFs, Office docs, images, "
            "Instagram Reels, videos, and shared ChatGPT links into clean AI-ready Markdown or RAG chunks."
        )
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("font-size: 14px; color: #475569; line-height: 1.4; background: transparent;")

        features_box = QFrame()
        features_box.setStyleSheet("background-color: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px;")
        f_layout = QVBoxLayout(features_box)
        f_layout.setContentsMargins(18, 14, 18, 14)
        f_layout.setSpacing(8)

        for feat in [
            "⚡  AI Smart Mode — Filters core architecture & cuts token usage up to 50%",
            "🌐  GitHub, PDF, Docs & OCR — Unified folder/file converter + RAG chunk builder",
            "🎬  Video, Insta Reel & ChatGPT — Transcribe Reels/videos or extract shared GPT chats"
        ]:
            lbl = QLabel(feat)
            lbl.setStyleSheet("font-size: 13px; color: #1E293B; font-weight: 600; border: none;")
            f_layout.addWidget(lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)

        btn_signup = QPushButton("Create Account (Sign Up)")
        btn_signup.setObjectName("PrimaryBtn")
        btn_signup.setMinimumHeight(42)
        btn_signup.clicked.connect(self.go_signup.emit)

        btn_login = QPushButton("Log In")
        btn_login.setMinimumHeight(42)
        btn_login.clicked.connect(self.go_login.emit)

        btn_row.addWidget(btn_signup, 1)
        btn_row.addWidget(btn_login, 1)

        btn_guest = QPushButton("Continue without Account →")
        btn_guest.setStyleSheet(
            "background: transparent; border: none; color: #64748B; "
            "font-weight: 600; text-decoration: underline;"
        )
        btn_guest.setCursor(Qt.PointingHandCursor)
        btn_guest.clicked.connect(self.go_guest.emit)

        card_layout.addWidget(badge, 0, Qt.AlignCenter)
        card_layout.addWidget(title)
        card_layout.addWidget(subtitle)
        card_layout.addWidget(features_box)
        card_layout.addLayout(btn_row)
        card_layout.addWidget(btn_guest, 0, Qt.AlignCenter)

        layout.addWidget(card)


# =====================================================================
# PAGE 1: LOGIN & SIGN UP PAGE
# =====================================================================
class AuthPage(QWidget):
    auth_success = Signal(dict)
    go_back = Signal()

    def __init__(self, auth_manager: AuthManager):
        super().__init__()
        self.auth_manager = auth_manager
        self.is_signup_mode = False
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)

        card = QFrame()
        card.setObjectName("HeroCard")
        card.setFixedWidth(440)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(34, 32, 34, 32)
        card_layout.setSpacing(14)

        top_bar = QHBoxLayout()
        back_btn = QPushButton("← Back to Welcome")
        back_btn.setStyleSheet("background: transparent; border: none; color: #475569; padding: 0;")
        back_btn.setCursor(Qt.PointingHandCursor)
        back_btn.clicked.connect(self.go_back.emit)
        top_bar.addWidget(back_btn)
        top_bar.addStretch()
        card_layout.addLayout(top_bar)

        self.header_lbl = QLabel("Welcome Back")
        self.header_lbl.setStyleSheet("font-size: 24px; font-weight: 800; color: #0F172A; background: transparent;")

        self.sub_lbl = QLabel("Log in to access your FileBundler workspace.")
        self.sub_lbl.setStyleSheet("font-size: 13px; color: #64748B; background: transparent;")

        self.name_lbl = QLabel("Full Name")
        self.name_lbl.setStyleSheet("font-weight: 600; background: transparent;")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g., Harsh Patel")

        email_lbl = QLabel("Email Address")
        email_lbl.setStyleSheet("font-weight: 600; background: transparent;")
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("you@example.com")

        pwd_lbl = QLabel("Password")
        pwd_lbl.setStyleSheet("font-weight: 600; background: transparent;")
        self.pwd_input = QLineEdit()
        self.pwd_input.setEchoMode(QLineEdit.Password)
        self.pwd_input.setPlaceholderText("Minimum 6 characters")
        self.pwd_input.returnPressed.connect(self.handle_submit)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #DC2626; font-weight: 600; font-size: 12px; background: transparent;")

        self.submit_btn = QPushButton("Log In")
        self.submit_btn.setObjectName("PrimaryBtn")
        self.submit_btn.setMinimumHeight(40)
        self.submit_btn.clicked.connect(self.handle_submit)

        self.switch_btn = QPushButton("Don't have an account? Sign Up")
        self.switch_btn.setStyleSheet("background: transparent; border: none; color: #2563EB; font-weight: 600;")
        self.switch_btn.setCursor(Qt.PointingHandCursor)
        self.switch_btn.clicked.connect(self.toggle_mode)

        card_layout.addWidget(self.header_lbl)
        card_layout.addWidget(self.sub_lbl)
        card_layout.addWidget(self.name_lbl)
        card_layout.addWidget(self.name_input)
        card_layout.addWidget(email_lbl)
        card_layout.addWidget(self.email_input)
        card_layout.addWidget(pwd_lbl)
        card_layout.addWidget(self.pwd_input)
        card_layout.addWidget(self.status_lbl)
        card_layout.addWidget(self.submit_btn)
        card_layout.addWidget(self.switch_btn, 0, Qt.AlignCenter)

        layout.addWidget(card)
        self.set_signup_mode(False)

    def set_signup_mode(self, signup: bool):
        self.is_signup_mode = signup
        self.status_lbl.clear()
        self.name_lbl.setVisible(signup)
        self.name_input.setVisible(signup)

        if signup:
            self.header_lbl.setText("Create an Account")
            self.sub_lbl.setText("Sign up to start bundling code, docs & chats for AI.")
            self.submit_btn.setText("Sign Up")
            self.switch_btn.setText("Already have an account? Log In")
        else:
            self.header_lbl.setText("Welcome Back")
            self.sub_lbl.setText("Log in to access your FileBundler workspace.")
            self.submit_btn.setText("Log In")
            self.switch_btn.setText("Don't have an account? Sign Up")

    def toggle_mode(self):
        self.set_signup_mode(not self.is_signup_mode)

    def handle_submit(self):
        email = self.email_input.text().strip()
        password = self.pwd_input.text()

        if self.is_signup_mode:
            full_name = self.name_input.text().strip()
            ok, msg = self.auth_manager.register_user(full_name, email, password)
            if not ok:
                self.status_lbl.setText(msg)
                return
            _, _, user = self.auth_manager.login_user(email, password)
            self.pwd_input.clear()
            self.auth_success.emit(user)
        else:
            ok, msg, user = self.auth_manager.login_user(email, password)
            if not ok:
                self.status_lbl.setText(msg)
                return
            self.pwd_input.clear()
            self.auth_success.emit(user)


# =====================================================================
# PAGE 2A: FILES, REPOS & DOCS BUNDLER TAB
# =====================================================================
class FilesBundlerTab(QWidget):
    def __init__(self):
        super().__init__()
        self.root_path: Path | None = None
        self.display_project_name: str = ""
        self.temp_github_dir: Path | None = None
        self.valid_files: list[Path] = []
        self.skipped_count: int = 0
        self.file_stats: dict[Path, tuple[int, int]] = {}
        self.text_cache: dict[Path, str] = {}
        self.selected_files: set[Path] = set()
        self.current_mode: str = "ai"
        self.current_output: str = ""
        self.current_chunks_json: str = ""

        self.setup_ui()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.path_input = QLineEdit()
        self.path_input.setPlaceholderText(
            "Paste GitHub URL, folder path, or PDF/Image/Doc path & press Enter..."
        )
        self.path_input.returnPressed.connect(self.load_from_input)

        self.load_btn = QPushButton("Load")
        self.load_btn.setFixedWidth(80)
        self.load_btn.clicked.connect(self.load_from_input)

        self.browse_file_btn = QPushButton("Browse File")
        self.browse_file_btn.setFixedWidth(115)
        self.browse_file_btn.clicked.connect(self.browse_single_file)

        self.browse_btn = QPushButton("Browse Folder")
        self.browse_btn.setFixedWidth(125)
        self.browse_btn.clicked.connect(self.browse_folder)

        top_row.addWidget(self.path_input, 1)
        top_row.addWidget(self.load_btn)
        top_row.addWidget(self.browse_file_btn)
        top_row.addWidget(self.browse_btn)
        main_layout.addLayout(top_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_all_data = QPushButton("All Data (Code + PDF + Docs + OCR)")
        self.btn_all_data.setCheckable(True)
        self.btn_all_data.clicked.connect(lambda: self.set_mode("all"))

        self.btn_selected_file = QPushButton("Selected File")
        self.btn_selected_file.setCheckable(True)
        self.btn_selected_file.clicked.connect(lambda: self.set_mode("selected"))

        self.btn_ai_required = QPushButton("AI Required Data")
        self.btn_ai_required.setCheckable(True)
        self.btn_ai_required.setChecked(True)
        self.btn_ai_required.clicked.connect(lambda: self.set_mode("ai"))

        self.btn_get_code = QPushButton("Generate AI Data")
        self.btn_get_code.setObjectName("PrimaryBtn")
        self.btn_get_code.clicked.connect(self.get_code)

        btn_row.addWidget(self.btn_all_data, 1)
        btn_row.addWidget(self.btn_selected_file, 1)
        btn_row.addWidget(self.btn_ai_required, 1)
        btn_row.addWidget(self.btn_get_code, 1)
        main_layout.addLayout(btn_row)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(6)

        # Left Panel
        left_panel = QFrame()
        left_panel.setObjectName("PanelFrame")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(10, 10, 10, 10)
        left_layout.setSpacing(8)

        self.folder_title_lbl = QLabel("Source: (None)")
        self.folder_title_lbl.setObjectName("SectionHeader")
        left_layout.addWidget(self.folder_title_lbl)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.tree_search_input = QLineEdit()
        self.tree_search_input.setPlaceholderText("Search file or folder name...")
        self.tree_search_input.textChanged.connect(self.on_tree_search_changed)

        self.clear_search_btn = QPushButton("✕")
        self.clear_search_btn.setFixedWidth(34)
        self.clear_search_btn.clicked.connect(self.tree_search_input.clear)

        search_row.addWidget(self.tree_search_input, 1)
        search_row.addWidget(self.clear_search_btn)
        left_layout.addLayout(search_row)

        self.mode_hint_lbl = QLabel("Supports Code, PDFs, DOCX/XLSX, Images (OCR), and GitHub URLs.")
        self.mode_hint_lbl.setStyleSheet("color: #64748B; font-size: 11.5px;")
        self.mode_hint_lbl.setWordWrap(True)
        left_layout.addWidget(self.mode_hint_lbl)

        self.ascii_tree = InteractiveAsciiTree(self)
        left_layout.addWidget(self.ascii_tree, 1)

        dl_lbl = QLabel("Download Path:")
        dl_lbl.setStyleSheet("font-weight: 600; font-size: 12px;")
        left_layout.addWidget(dl_lbl)

        dl_row = QHBoxLayout()
        dl_row.setSpacing(6)
        self.download_path_input = QLineEdit()
        self.download_path_input.setReadOnly(True)
        self.download_path_input.setPlaceholderText("Saved file path will appear here...")

        self.copy_path_btn = QPushButton("Copy")
        self.copy_path_btn.setFixedWidth(65)
        self.copy_path_btn.clicked.connect(self.copy_download_path)

        dl_row.addWidget(self.download_path_input, 1)
        dl_row.addWidget(self.copy_path_btn)
        left_layout.addLayout(dl_row)

        # Right Panel
        right_panel = QFrame()
        right_panel.setObjectName("PanelFrame")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(10, 10, 10, 10)
        right_layout.setSpacing(8)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(10)

        self.lbl_included = QLabel("Included File: 0")
        self.lbl_skipped = QLabel("Skipped File: 0")
        self.lbl_chunks = QLabel("Chunks: 0")
        self.lbl_words = QLabel("Total Word: 0")
        self.lbl_tokens = QLabel("Total Token: 0")

        for lbl in (self.lbl_included, self.lbl_skipped, self.lbl_chunks, self.lbl_words, self.lbl_tokens):
            lbl.setObjectName("MetricPill")
            stats_row.addWidget(lbl)
        stats_row.addStretch()
        right_layout.addLayout(stats_row)

        self.data_panel = QTextEdit()
        self.data_panel.setReadOnly(True)
        self.data_panel.setFont(QFont("Consolas", 10))
        self.data_panel.setPlaceholderText(
            "Load a GitHub repo, folder, PDF, Office doc, or image to convert it into AI-ready Markdown or RAG chunks..."
        )
        right_layout.addWidget(self.data_panel, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        self.btn_clear = QPushButton("Clear All")
        self.btn_clear.clicked.connect(self.clear_all)

        self.btn_copy_all = QPushButton("Copy All")
        self.btn_copy_all.clicked.connect(self.copy_all_code)

        self.btn_convert_chunks = QPushButton("1. Convert to Chunks")
        self.btn_convert_chunks.setObjectName("ChunkBtn")
        self.btn_convert_chunks.clicked.connect(self.convert_to_chunks)

        self.btn_download_chunks = QPushButton("2. Download Chunks (.json)")
        self.btn_download_chunks.setEnabled(False)
        self.btn_download_chunks.clicked.connect(self.download_chunks_json)

        self.btn_tree_only = QPushButton("Tree (.txt)")
        self.btn_tree_only.clicked.connect(self.download_tree_only)

        self.btn_dl_txt = QPushButton("Download .txt")
        self.btn_dl_txt.clicked.connect(lambda: self.download_code("txt"))

        self.btn_dl_md = QPushButton("Download .md")
        self.btn_dl_md.setObjectName("PrimaryBtn")
        self.btn_dl_md.clicked.connect(lambda: self.download_code("md"))

        bottom_row.addWidget(self.btn_clear)
        bottom_row.addWidget(self.btn_copy_all)
        bottom_row.addStretch()
        bottom_row.addWidget(self.btn_convert_chunks)
        bottom_row.addWidget(self.btn_download_chunks)
        bottom_row.addWidget(self.btn_tree_only)
        bottom_row.addWidget(self.btn_dl_txt)
        bottom_row.addWidget(self.btn_dl_md)
        right_layout.addLayout(bottom_row)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([410, 850])
        main_layout.addWidget(splitter, 1)

    def cleanup_temp_github(self):
        if self.temp_github_dir and self.temp_github_dir.exists():
            shutil.rmtree(self.temp_github_dir, ignore_errors=True)
            self.temp_github_dir = None

    def set_loading_state(self, loading: bool, message: str = ""):
        self.load_btn.setEnabled(not loading)
        self.browse_btn.setEnabled(not loading)
        self.browse_file_btn.setEnabled(not loading)
        self.btn_get_code.setEnabled(not loading)
        if loading:
            self.folder_title_lbl.setText("Processing & Converting...")
            self.data_panel.setPlainText(message)

    def browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Project Folder")
        if folder:
            self.path_input.setText(folder)
            self.start_source_load(folder, is_github=False)

    def browse_single_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Document, Image, or Code File",
            "",
            "All Supported (*.pdf *.docx *.xlsx *.pptx *.png *.jpg *.jpeg *.py *.java *.dart *.md *.txt *.csv *.json);;All Files (*)"
        )
        if file_path:
            self.path_input.setText(file_path)
            self.start_source_load(file_path, is_github=False)

    def load_from_input(self):
        raw_text = self.path_input.text().strip().strip('"')
        if not raw_text:
            return
        if is_github_url(raw_text):
            self.start_source_load(raw_text, is_github=True)
        elif Path(raw_text).exists():
            self.start_source_load(raw_text, is_github=False)
        else:
            QMessageBox.warning(self, "Invalid Input", "Enter a valid folder, file path, or GitHub URL.")

    def start_source_load(self, source_str: str, is_github: bool):
        msg = f"Fetching & scanning {source_str} ...\n(Converting PDFs, Office files, and OCR images if present)"
        self.set_loading_state(True, msg)

        self.worker = SourceLoadWorker(source_str, is_github)
        self.worker.finished.connect(self.on_source_loaded)
        self.worker.error.connect(self.on_source_error)
        self.worker.start()

    def on_source_loaded(self, root_path: Path, temp_dir: Path | None, display_name: str, metrics: dict):
        self.cleanup_temp_github()
        self.temp_github_dir = temp_dir
        self.root_path = root_path.resolve()
        self.display_project_name = display_name

        self.set_loading_state(False)
        self.folder_title_lbl.setText(f"Source: {self.display_project_name}")
        self.tree_search_input.clear()
        self.download_path_input.clear()
        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)
        self.lbl_chunks.setText("Chunks: 0")

        self.valid_files = metrics["valid_files"]
        self.skipped_count = metrics["skipped_count"]
        self.file_stats = metrics["file_stats"]
        self.text_cache = metrics.get("text_cache", {})

        self.lbl_skipped.setText(f"Skipped File: {self.skipped_count}")
        self.ascii_tree.build_rows(
            self.root_path,
            self.valid_files,
            self.file_stats,
            display_root_name=self.display_project_name
        )
        self.set_mode(self.current_mode)
        self.get_code()

    def on_source_error(self, err_msg: str):
        self.set_loading_state(False)
        self.folder_title_lbl.setText("Source: (Error)")
        self.data_panel.clear()
        QMessageBox.critical(self, "Load Error", err_msg)

    def get_selected_dirs(self) -> set[Path]:
        selected_dirs: set[Path] = set()
        if self.root_path and self.root_path.is_dir():
            all_dirs = {self.root_path}
            for f in self.valid_files:
                for p in f.parents:
                    if self.root_path == p or self.root_path in p.parents:
                        all_dirs.add(p)

            for d in all_dirs:
                sub_files = [f for f in self.valid_files if d == f.parent or d in f.parents]
                if sub_files and all(f in self.selected_files for f in sub_files):
                    selected_dirs.add(d)
        return selected_dirs

    def on_tree_search_changed(self, text: str):
        if not self.root_path:
            return
        self.ascii_tree.set_search_filter(text, self.selected_files, self.get_selected_dirs())

    def set_mode(self, mode: str):
        self.current_mode = mode
        self.btn_all_data.setChecked(mode == "all")
        self.btn_selected_file.setChecked(mode == "selected")
        self.btn_ai_required.setChecked(mode == "ai")

        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)
        self.lbl_chunks.setText("Chunks: 0")

        if mode == "selected":
            self.mode_hint_lbl.setText("🟣 Selected File Mode: Click any item below to toggle selection (Purple = Selected).")
            self.mode_hint_lbl.setStyleSheet("color: #7C3AED; font-weight: 600; font-size: 11.5px;")
        elif mode == "ai":
            self.mode_hint_lbl.setText("⚡ AI Required Data: Purple items will be extracted. Click 'Selected File' to customize.")
            self.mode_hint_lbl.setStyleSheet("color: #475569; font-size: 11.5px;")
            if self.root_path:
                self.selected_files = {f for f in self.valid_files if is_ai_essential_file(f, self.root_path)}
        elif mode == "all":
            self.mode_hint_lbl.setText("📦 All Data: All Code, PDFs, Office docs & OCR images included.")
            self.mode_hint_lbl.setStyleSheet("color: #475569; font-size: 11.5px;")
            self.selected_files = set(self.valid_files)

        self.update_tree_highlights()

    def on_ascii_tree_clicked(self, path: Path):
        if self.current_mode != "selected":
            return

        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)
        self.lbl_chunks.setText("Chunks: 0")

        if path.is_dir():
            sub_files = [f for f in self.valid_files if path == f.parent or path in f.parents]
            if not sub_files:
                return
            all_already_selected = all(f in self.selected_files for f in sub_files)
            if all_already_selected:
                for f in sub_files:
                    self.selected_files.discard(f)
            else:
                for f in sub_files:
                    self.selected_files.add(f)
        else:
            if path in self.selected_files:
                self.selected_files.discard(path)
            else:
                self.selected_files.add(path)

        self.update_tree_highlights()

    def update_tree_highlights(self):
        self.ascii_tree.render_tree(self.selected_files, self.get_selected_dirs())

    def _get_target_files_and_label(self) -> tuple[list[Path], str]:
        if self.current_mode == "all":
            return self.valid_files, "All Data"
        elif self.current_mode == "ai":
            return [f for f in self.valid_files if is_ai_essential_file(f, self.root_path)], "AI Required Data"
        else:
            return list(self.selected_files), "Selected File"

    def get_code(self):
        if not self.root_path:
            QMessageBox.warning(self, "No Source", "Please load a file, folder, or GitHub URL first.")
            return

        target_files, label = self._get_target_files_and_label()
        if not target_files:
            QMessageBox.information(self, "No Files Selected", "Please select at least one file in the tree.")
            return

        res = bundle_selected_files(
            str(self.root_path),
            target_files,
            mode_label=label,
            display_root_name=self.display_project_name,
            text_cache=self.text_cache
        )
        self.current_output = res["content"]
        self.data_panel.setPlainText(self.current_output)

        self.lbl_included.setText(f"Included File: {res['included_count']}")
        self.lbl_skipped.setText(f"Skipped File: {self.skipped_count}")
        self.lbl_words.setText(f"Total Word: {res['total_words']:,}")
        self.lbl_tokens.setText(f"Total Token: {res['total_tokens']:,}")

    def convert_to_chunks(self):
        if not self.root_path:
            QMessageBox.warning(self, "No Source", "Please load a file, folder, or GitHub URL first.")
            return

        target_files, _ = self._get_target_files_and_label()
        if not target_files:
            QMessageBox.information(self, "No Files Selected", "Please select at least one file first.")
            return

        chunks_json = build_rag_chunks_json(
            str(self.root_path),
            target_files,
            text_cache=self.text_cache
        )
        parsed_chunks = json.loads(chunks_json)

        self.current_chunks_json = chunks_json
        self.current_output = chunks_json
        self.data_panel.setPlainText(chunks_json)

        self.lbl_included.setText(f"Included File: {len(target_files)}")
        self.lbl_chunks.setText(f"Chunks: {len(parsed_chunks):,}")
        self.lbl_words.setText(f"Total Word: {len(chunks_json.split()):,}")
        self.lbl_tokens.setText(f"Total Token: {len(chunks_json) // 4:,}")
        self.btn_download_chunks.setEnabled(True)

    def download_chunks_json(self):
        if not self.root_path:
            QMessageBox.warning(self, "No Source", "Please load a file, folder, or GitHub URL first.")
            return
        if not self.current_chunks_json:
            self.convert_to_chunks()
            if not self.current_chunks_json:
                return

        safe_name = self.display_project_name.replace("/", "_")
        save_path, _ = QFileDialog.getSaveFileName(
            self, "Download RAG Chunks JSON", f"{safe_name}_rag_chunks.json", "JSON Files (*.json)"
        )
        if save_path:
            Path(save_path).write_text(self.current_chunks_json, encoding="utf-8")
            self.download_path_input.setText(save_path)

    def download_tree_only(self):
        if not self.root_path:
            QMessageBox.warning(self, "No Source", "Please load a project or GitHub link first.")
            return

        tree_lines = [
            f"{row['prefix']}{row['name_label']}{row['stats_label']}"
            for row in self.ascii_tree.visible_rows
        ]
        tree_text = "\n".join(tree_lines)

        self.current_output = tree_text
        self.data_panel.setPlainText(tree_text)
        self.lbl_words.setText(f"Total Word: {len(tree_text.split()):,}")
        self.lbl_tokens.setText(f"Total Token: {len(tree_text) // 4:,}")

        safe_name = self.display_project_name.replace("/", "_")
        save_path, _ = QFileDialog.getSaveFileName(
            self, "Save Structure", f"{safe_name}_structure.txt", "Text Files (*.txt)"
        )
        if save_path:
            Path(save_path).write_text(tree_text, encoding="utf-8")
            self.download_path_input.setText(save_path)

    def clear_all(self):
        self.data_panel.clear()
        self.current_output = ""
        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)
        self.lbl_included.setText("Included File: 0")
        self.lbl_chunks.setText("Chunks: 0")
        self.lbl_words.setText("Total Word: 0")
        self.lbl_tokens.setText("Total Token: 0")

    def copy_all_code(self):
        if self.current_output:
            QApplication.clipboard().setText(self.current_output)
            QMessageBox.information(self, "Copied", "Output copied to clipboard!")

    def download_code(self, ext: str):
        if not self.current_output or not self.root_path:
            QMessageBox.warning(self, "No Output", "Load a source or click 'Generate AI Data' first.")
            return

        safe_name = self.display_project_name.replace("/", "_")
        default_name = f"{safe_name}_ai_ready.{ext}"
        file_filter = "Text Files (*.txt)" if ext == "txt" else "Markdown Files (*.md)"
        save_path, _ = QFileDialog.getSaveFileName(self, f"Download .{ext}", default_name, file_filter)
        if save_path:
            Path(save_path).write_text(self.current_output, encoding="utf-8")
            self.download_path_input.setText(save_path)

    def copy_download_path(self):
        path_text = self.download_path_input.text().strip()
        if path_text:
            QApplication.clipboard().setText(path_text)


# =====================================================================
# PAGE 2B: VIDEO & INSTAGRAM REEL EXTRACTOR TAB
# =====================================================================
class VideoReelExtractorTab(QWidget):
    def __init__(self):
        super().__init__()
        self.current_title: str = "video_extract"
        self.current_output: str = ""
        self.current_chunks_json: str = ""
        self.setup_ui()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.video_input = QLineEdit()
        self.video_input.setPlaceholderText(
            "Paste Instagram Reel link (instagram.com/reel/...), YouTube URL, or select local video..."
        )
        self.video_input.returnPressed.connect(self.start_extraction)

        self.browse_vid_btn = QPushButton("Browse Video File")
        self.browse_vid_btn.setFixedWidth(145)
        self.browse_vid_btn.clicked.connect(self.browse_local_video)

        self.extract_btn = QPushButton("🎬 Extract Video Data")
        self.extract_btn.setObjectName("PrimaryBtn")
        self.extract_btn.setFixedWidth(175)
        self.extract_btn.clicked.connect(self.start_extraction)

        top_row.addWidget(self.video_input, 1)
        top_row.addWidget(self.browse_vid_btn)
        top_row.addWidget(self.extract_btn)
        main_layout.addLayout(top_row)

        opt_bar = QFrame()
        opt_bar.setObjectName("PanelFrame")
        opt_layout = QHBoxLayout(opt_bar)
        opt_layout.setContentsMargins(12, 8, 12, 8)
        opt_layout.setSpacing(16)

        model_lbl = QLabel("Whisper Speech Model:")
        model_lbl.setStyleSheet("font-weight: 600; background: transparent;")

        self.model_combo = QComboBox()
        self.model_combo.addItems(["tiny (Fastest)", "base (Balanced)", "small (High Accuracy)"])
        self.model_combo.setCurrentIndex(1)

        self.ts_checkbox = QCheckBox("Include Timestamped Transcript ([00:00 -> 00:05])")
        self.ts_checkbox.setChecked(True)
        self.ts_checkbox.setStyleSheet("font-weight: 600; background: transparent;")

        self.status_lbl = QLabel("Ready — Supports Instagram Reels, YouTube Videos/Shorts & Local MP4/MKV/MOV")
        self.status_lbl.setStyleSheet("color: #475569; font-weight: 600; background: transparent;")

        opt_layout.addWidget(model_lbl)
        opt_layout.addWidget(self.model_combo)
        opt_layout.addWidget(self.ts_checkbox)
        opt_layout.addStretch()
        opt_layout.addWidget(self.status_lbl)
        main_layout.addWidget(opt_bar)

        panel = QFrame()
        panel.setObjectName("PanelFrame")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)

        self.lbl_chunks = QLabel("Chunks: 0")
        self.lbl_words = QLabel("Total Word: 0")
        self.lbl_tokens = QLabel("Total Token: 0")

        for lbl in (self.lbl_chunks, self.lbl_words, self.lbl_tokens):
            lbl.setObjectName("MetricPill")
            metrics_row.addWidget(lbl)

        metrics_row.addStretch()

        dl_lbl = QLabel("Saved Path:")
        dl_lbl.setStyleSheet("font-weight: 600; background: transparent;")
        self.saved_path_input = QLineEdit()
        self.saved_path_input.setReadOnly(True)
        self.saved_path_input.setFixedWidth(320)
        self.saved_path_input.setPlaceholderText("Saved file path...")

        copy_path_btn = QPushButton("Copy")
        copy_path_btn.clicked.connect(self.copy_saved_path)

        metrics_row.addWidget(dl_lbl)
        metrics_row.addWidget(self.saved_path_input)
        metrics_row.addWidget(copy_path_btn)
        panel_layout.addLayout(metrics_row)

        self.output_box = QTextEdit()
        self.output_box.setReadOnly(True)
        self.output_box.setFont(QFont("Consolas", 10))
        self.output_box.setPlaceholderText(
            "Paste an Instagram Reel URL, YouTube link, or browse a local video file above, then click 'Extract Video Data'...\n\n"
            "FileBundler will download the audio + post caption and transcribe all spoken words locally using Whisper AI."
        )
        panel_layout.addWidget(self.output_box, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        btn_clear = QPushButton("Clear")
        btn_clear.clicked.connect(self.clear_output)

        btn_copy = QPushButton("Copy All")
        btn_copy.clicked.connect(self.copy_output)

        self.btn_convert_chunks = QPushButton("1. Convert to Chunks")
        self.btn_convert_chunks.setObjectName("ChunkBtn")
        self.btn_convert_chunks.clicked.connect(self.convert_to_chunks)

        self.btn_download_chunks = QPushButton("2. Download Chunks (.json)")
        self.btn_download_chunks.setEnabled(False)
        self.btn_download_chunks.clicked.connect(self.download_chunks)

        btn_dl_txt = QPushButton("Download .txt")
        btn_dl_txt.clicked.connect(lambda: self.download_text("txt"))

        btn_dl_md = QPushButton("Download .md")
        btn_dl_md.setObjectName("PrimaryBtn")
        btn_dl_md.clicked.connect(lambda: self.download_text("md"))

        bottom_row.addWidget(btn_clear)
        bottom_row.addWidget(btn_copy)
        bottom_row.addStretch()
        bottom_row.addWidget(self.btn_convert_chunks)
        bottom_row.addWidget(self.btn_download_chunks)
        bottom_row.addWidget(btn_dl_txt)
        bottom_row.addWidget(btn_dl_md)
        panel_layout.addLayout(bottom_row)

        main_layout.addWidget(panel, 1)

    def browse_local_video(self):
        vid_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Video or Audio File",
            "",
            "Video & Audio (*.mp4 *.mkv *.mov *.avi *.webm *.mp3 *.wav *.m4a);;All Files (*)"
        )
        if vid_path:
            self.video_input.setText(vid_path)

    def start_extraction(self):
        raw = self.video_input.text().strip().strip('"')
        if not raw:
            QMessageBox.warning(self, "Input Required", "Paste an Instagram Reel/Video link or select a local video file.")
            return

        is_url = raw.startswith(("http://", "https://"))
        if not is_url and not Path(raw).is_file():
            QMessageBox.warning(self, "Invalid Source", "Enter a valid video URL or select an existing local video file.")
            return

        model_size = self.model_combo.currentText().split()[0]
        include_ts = self.ts_checkbox.isChecked()

        self.extract_btn.setEnabled(False)
        self.browse_vid_btn.setEnabled(False)
        self.status_lbl.setText("⏳ Downloading & transcribing audio with Whisper AI...")
        self.output_box.setPlainText(
            f"Processing: {raw}\n"
            f"Model: Whisper ({model_size})\n\n"
            "Please wait while audio is extracted and transcribed..."
        )

        self.worker = VideoExtractWorker(raw, is_url, model_size, include_ts)
        self.worker.finished.connect(self.on_extraction_done)
        self.worker.error.connect(self.on_extraction_error)
        self.worker.start()

    def on_extraction_done(self, result: dict):
        self.extract_btn.setEnabled(True)
        self.browse_vid_btn.setEnabled(True)

        self.current_title = re.sub(r"[^\w\-]+", "_", result["title"])[:50] or "video_transcript"
        self.current_output = result["content"]
        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)

        self.output_box.setPlainText(self.current_output)
        self.lbl_chunks.setText("Chunks: 0")
        self.lbl_words.setText(f"Total Word: {result['word_count']:,}")
        self.lbl_tokens.setText(f"Total Token: {result['est_tokens']:,}")
        self.status_lbl.setText("✅ Extraction Complete!")

    def on_extraction_error(self, err_msg: str):
        self.extract_btn.setEnabled(True)
        self.browse_vid_btn.setEnabled(True)
        self.status_lbl.setText("❌ Extraction Failed")
        self.output_box.clear()
        QMessageBox.critical(self, "Video Extraction Error", err_msg)

    def convert_to_chunks(self):
        if not self.current_output:
            QMessageBox.warning(self, "No Transcript", "Extract video or Reel data first.")
            return

        chunks_json = build_video_chunks_json(self.current_title, self.current_output)
        parsed = json.loads(chunks_json)

        self.current_chunks_json = chunks_json
        self.current_output = chunks_json
        self.output_box.setPlainText(chunks_json)

        self.lbl_chunks.setText(f"Chunks: {len(parsed):,}")
        self.lbl_words.setText(f"Total Word: {len(chunks_json.split()):,}")
        self.lbl_tokens.setText(f"Total Token: {len(chunks_json) // 4:,}")
        self.btn_download_chunks.setEnabled(True)

    def download_chunks(self):
        if not self.current_chunks_json:
            self.convert_to_chunks()
            if not self.current_chunks_json:
                return
        save_path, _ = QFileDialog.getSaveFileName(
            self, "Save Video RAG Chunks", f"{self.current_title}_chunks.json", "JSON Files (*.json)"
        )
        if save_path:
            Path(save_path).write_text(self.current_chunks_json, encoding="utf-8")
            self.saved_path_input.setText(save_path)

    def download_text(self, ext: str):
        if not self.current_output:
            QMessageBox.warning(self, "No Output", "Extract video data first.")
            return
        file_filter = "Text Files (*.txt)" if ext == "txt" else "Markdown Files (*.md)"
        save_path, _ = QFileDialog.getSaveFileName(
            self, f"Download .{ext}", f"{self.current_title}.{ext}", file_filter
        )
        if save_path:
            Path(save_path).write_text(self.current_output, encoding="utf-8")
            self.saved_path_input.setText(save_path)

    def copy_output(self):
        if self.current_output:
            QApplication.clipboard().setText(self.current_output)
            QMessageBox.information(self, "Copied", "Video transcript copied to clipboard!")

    def copy_saved_path(self):
        p = self.saved_path_input.text().strip()
        if p:
            QApplication.clipboard().setText(p)

    def clear_output(self):
        self.output_box.clear()
        self.current_output = ""
        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)
        self.lbl_chunks.setText("Chunks: 0")
        self.lbl_words.setText("Total Word: 0")
        self.lbl_tokens.setText("Total Token: 0")


# =====================================================================
# PAGE 2C: CHATGPT SHARE LINK EXTRACTOR TAB
# =====================================================================
class ChatGptLinkTab(QWidget):
    def __init__(self):
        super().__init__()
        self.current_title: str = "chatgpt_conversation"
        self.current_output: str = ""
        self.current_chunks_json: str = ""
        self.setup_ui()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText(
            "Paste public ChatGPT share link (https://chatgpt.com/share/...) & press Enter..."
        )
        self.url_input.returnPressed.connect(self.start_extraction)

        self.extract_btn = QPushButton("💬 Extract ChatGPT Data")
        self.extract_btn.setObjectName("PrimaryBtn")
        self.extract_btn.setFixedWidth(195)
        self.extract_btn.clicked.connect(self.start_extraction)

        top_row.addWidget(self.url_input, 1)
        top_row.addWidget(self.extract_btn)
        main_layout.addLayout(top_row)

        info_bar = QFrame()
        info_bar.setObjectName("PanelFrame")
        info_layout = QHBoxLayout(info_bar)
        info_layout.setContentsMargins(12, 8, 12, 8)
        self.status_lbl = QLabel(
            "Tip: In ChatGPT, click 'Share' -> 'Create Link' (chatgpt.com/share/...) and paste it above."
        )
        self.status_lbl.setStyleSheet("color: #475569; font-weight: 600; background: transparent;")
        info_layout.addWidget(self.status_lbl)
        main_layout.addWidget(info_bar)

        panel = QFrame()
        panel.setObjectName("PanelFrame")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(12, 12, 12, 12)
        panel_layout.setSpacing(10)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)

        self.lbl_msgs = QLabel("Messages: 0")
        self.lbl_chunks = QLabel("Chunks: 0")
        self.lbl_words = QLabel("Total Word: 0")
        self.lbl_tokens = QLabel("Total Token: 0")

        for lbl in (self.lbl_msgs, self.lbl_chunks, self.lbl_words, self.lbl_tokens):
            lbl.setObjectName("MetricPill")
            metrics_row.addWidget(lbl)

        metrics_row.addStretch()

        dl_lbl = QLabel("Saved Path:")
        dl_lbl.setStyleSheet("font-weight: 600; background: transparent;")
        self.saved_path_input = QLineEdit()
        self.saved_path_input.setReadOnly(True)
        self.saved_path_input.setFixedWidth(320)
        self.saved_path_input.setPlaceholderText("Saved file path...")

        copy_path_btn = QPushButton("Copy")
        copy_path_btn.clicked.connect(self.copy_saved_path)

        metrics_row.addWidget(dl_lbl)
        metrics_row.addWidget(self.saved_path_input)
        metrics_row.addWidget(copy_path_btn)
        panel_layout.addLayout(metrics_row)

        self.output_box = QTextEdit()
        self.output_box.setReadOnly(True)
        self.output_box.setFont(QFont("Consolas", 10))
        self.output_box.setPlaceholderText(
            "Extracted User prompts and ChatGPT responses will appear here in clean Markdown..."
        )
        panel_layout.addWidget(self.output_box, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        btn_clear = QPushButton("Clear")
        btn_clear.clicked.connect(self.clear_output)

        btn_copy = QPushButton("Copy All")
        btn_copy.clicked.connect(self.copy_output)

        self.btn_convert_chunks = QPushButton("1. Convert to Chunks")
        self.btn_convert_chunks.setObjectName("ChunkBtn")
        self.btn_convert_chunks.clicked.connect(self.convert_to_chunks)

        self.btn_download_chunks = QPushButton("2. Download Chunks (.json)")
        self.btn_download_chunks.setEnabled(False)
        self.btn_download_chunks.clicked.connect(self.download_chunks)

        btn_dl_txt = QPushButton("Download .txt")
        btn_dl_txt.clicked.connect(lambda: self.download_text("txt"))

        btn_dl_md = QPushButton("Download .md")
        btn_dl_md.setObjectName("PrimaryBtn")
        btn_dl_md.clicked.connect(lambda: self.download_text("md"))

        bottom_row.addWidget(btn_clear)
        bottom_row.addWidget(btn_copy)
        bottom_row.addStretch()
        bottom_row.addWidget(self.btn_convert_chunks)
        bottom_row.addWidget(self.btn_download_chunks)
        bottom_row.addWidget(btn_dl_txt)
        bottom_row.addWidget(btn_dl_md)
        panel_layout.addLayout(bottom_row)

        main_layout.addWidget(panel, 1)

    def start_extraction(self):
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.warning(self, "URL Required", "Please paste a ChatGPT share link first.")
            return

        self.extract_btn.setEnabled(False)
        self.status_lbl.setText("⏳ Fetching shared ChatGPT conversation...")
        self.output_box.setPlainText(f"Fetching: {url} ...")

        self.worker = ChatGptFetchWorker(url)
        self.worker.finished.connect(self.on_done)
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def on_done(self, result: dict):
        self.extract_btn.setEnabled(True)
        self.current_title = re.sub(r"[^\w\-]+", "_", result["title"])[:50] or "chatgpt_chat"
        self.current_output = result["content"]
        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)

        self.output_box.setPlainText(self.current_output)
        self.lbl_msgs.setText(f"Messages: {result['message_count']}")
        self.lbl_chunks.setText("Chunks: 0")
        self.lbl_words.setText(f"Total Word: {result['word_count']:,}")
        self.lbl_tokens.setText(f"Total Token: {result['est_tokens']:,}")
        self.status_lbl.setText(f"✅ Extracted '{result['title']}' ({result['message_count']} messages)")

    def on_error(self, err_msg: str):
        self.extract_btn.setEnabled(True)
        self.status_lbl.setText("❌ Extraction Failed")
        self.output_box.clear()
        QMessageBox.critical(self, "ChatGPT Extraction Error", err_msg)

    def convert_to_chunks(self):
        if not self.current_output:
            QMessageBox.warning(self, "No Data", "Extract a ChatGPT link first.")
            return

        chunks_json = build_chatgpt_chunks_json(self.current_title, self.current_output)
        parsed = json.loads(chunks_json)

        self.current_chunks_json = chunks_json
        self.current_output = chunks_json
        self.output_box.setPlainText(chunks_json)

        self.lbl_chunks.setText(f"Chunks: {len(parsed):,}")
        self.lbl_words.setText(f"Total Word: {len(chunks_json.split()):,}")
        self.lbl_tokens.setText(f"Total Token: {len(chunks_json) // 4:,}")
        self.btn_download_chunks.setEnabled(True)

    def download_chunks(self):
        if not self.current_chunks_json:
            self.convert_to_chunks()
            if not self.current_chunks_json:
                return
        save_path, _ = QFileDialog.getSaveFileName(
            self, "Save ChatGPT RAG Chunks", f"{self.current_title}_chunks.json", "JSON Files (*.json)"
        )
        if save_path:
            Path(save_path).write_text(self.current_chunks_json, encoding="utf-8")
            self.saved_path_input.setText(save_path)

    def download_text(self, ext: str):
        if not self.current_output:
            QMessageBox.warning(self, "No Output", "Extract a ChatGPT link first.")
            return
        file_filter = "Text Files (*.txt)" if ext == "txt" else "Markdown Files (*.md)"
        save_path, _ = QFileDialog.getSaveFileName(
            self, f"Download .{ext}", f"{self.current_title}.{ext}", file_filter
        )
        if save_path:
            Path(save_path).write_text(self.current_output, encoding="utf-8")
            self.saved_path_input.setText(save_path)

    def copy_output(self):
        if self.current_output:
            QApplication.clipboard().setText(self.current_output)
            QMessageBox.information(self, "Copied", "ChatGPT conversation copied to clipboard!")

    def copy_saved_path(self):
        p = self.saved_path_input.text().strip()
        if p:
            QApplication.clipboard().setText(p)

    def clear_output(self):
        self.output_box.clear()
        self.current_output = ""
        self.current_chunks_json = ""
        self.btn_download_chunks.setEnabled(False)
        self.lbl_msgs.setText("Messages: 0")
        self.lbl_chunks.setText("Chunks: 0")
        self.lbl_words.setText("Total Word: 0")
        self.lbl_tokens.setText("Total Token: 0")


# =====================================================================
# PAGE 2: UNIFIED WORKSPACE SHELL (TOP NAV: FILES vs VIDEO vs CHATGPT)
# =====================================================================
class FileBundlerWorkspace(QWidget):
    logout_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(10)

        nav_bar = QHBoxLayout()
        nav_bar.setSpacing(10)

        brand_lbl = QLabel("FileBundler")
        brand_lbl.setStyleSheet("font-size: 17px; font-weight: 800; color: #0F172A;")

        self.nav_files_btn = QPushButton("📁 Files, Repos & Docs")
        self.nav_files_btn.setCheckable(True)
        self.nav_files_btn.setChecked(True)
        self.nav_files_btn.clicked.connect(lambda: self.switch_tab(0))

        self.nav_video_btn = QPushButton("🎬 Video & Insta Reel")
        self.nav_video_btn.setCheckable(True)
        self.nav_video_btn.clicked.connect(lambda: self.switch_tab(1))

        self.nav_chatgpt_btn = QPushButton("💬 ChatGPT Link")
        self.nav_chatgpt_btn.setCheckable(True)
        self.nav_chatgpt_btn.clicked.connect(lambda: self.switch_tab(2))

        self.user_badge = QLabel("👤 Guest Mode")
        self.user_badge.setStyleSheet(
            "background-color: #EFF6FF; color: #1E40AF; border: 1px solid #BFDBFE; "
            "border-radius: 6px; padding: 5px 10px; font-weight: 600;"
        )

        logout_btn = QPushButton("Logout / Start Page")
        logout_btn.clicked.connect(self.logout_requested.emit)

        nav_bar.addWidget(brand_lbl)
        nav_bar.addSpacing(12)
        nav_bar.addWidget(self.nav_files_btn)
        nav_bar.addWidget(self.nav_video_btn)
        nav_bar.addWidget(self.nav_chatgpt_btn)
        nav_bar.addStretch()
        nav_bar.addWidget(self.user_badge)
        nav_bar.addWidget(logout_btn)
        layout.addLayout(nav_bar)

        self.inner_stack = QStackedWidget()
        self.files_tab = FilesBundlerTab()
        self.video_tab = VideoReelExtractorTab()
        self.chatgpt_tab = ChatGptLinkTab()

        self.inner_stack.addWidget(self.files_tab)    # Index 0
        self.inner_stack.addWidget(self.video_tab)    # Index 1
        self.inner_stack.addWidget(self.chatgpt_tab)  # Index 2
        layout.addWidget(self.inner_stack, 1)

    def switch_tab(self, index: int):
        self.inner_stack.setCurrentIndex(index)
        self.nav_files_btn.setChecked(index == 0)
        self.nav_video_btn.setChecked(index == 1)
        self.nav_chatgpt_btn.setChecked(index == 2)

    def set_current_user(self, user: dict | None):
        if user:
            self.user_badge.setText(f"👤 {user['full_name']} ({user['email']})")
        else:
            self.user_badge.setText("👤 Guest Mode")

    def cleanup_temp_github(self):
        self.files_tab.cleanup_temp_github()


# =====================================================================
# MAIN APPLICATION SHELL (WELCOME -> AUTH -> WORKSPACE)
# =====================================================================
class FileBundlerApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FileBundler — Universal Data-to-AI Studio")
        self.resize(1340, 840)

        self.auth_manager = AuthManager()
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.welcome_page = WelcomePage()
        self.auth_page = AuthPage(self.auth_manager)
        self.workspace_page = FileBundlerWorkspace()

        self.stack.addWidget(self.welcome_page)    # Index 0
        self.stack.addWidget(self.auth_page)       # Index 1
        self.stack.addWidget(self.workspace_page)  # Index 2

        self.welcome_page.go_login.connect(self.open_login)
        self.welcome_page.go_signup.connect(self.open_signup)
        self.welcome_page.go_guest.connect(self.open_as_guest)

        self.auth_page.go_back.connect(lambda: self.stack.setCurrentWidget(self.welcome_page))
        self.auth_page.auth_success.connect(self.on_authenticated)

        self.workspace_page.logout_requested.connect(self.handle_logout)

        self.apply_global_styles()
        self.stack.setCurrentWidget(self.welcome_page)

    def open_login(self):
        self.auth_page.set_signup_mode(False)
        self.stack.setCurrentWidget(self.auth_page)

    def open_signup(self):
        self.auth_page.set_signup_mode(True)
        self.stack.setCurrentWidget(self.auth_page)

    def open_as_guest(self):
        self.workspace_page.set_current_user(None)
        self.stack.setCurrentWidget(self.workspace_page)

    def on_authenticated(self, user: dict):
        self.workspace_page.set_current_user(user)
        self.stack.setCurrentWidget(self.workspace_page)

    def handle_logout(self):
        self.workspace_page.set_current_user(None)
        self.stack.setCurrentWidget(self.welcome_page)

    def closeEvent(self, event):
        self.workspace_page.cleanup_temp_github()
        super().closeEvent(event)

    def apply_global_styles(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #F8FAFC;
                color: #0F172A;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
            }
            QFrame#HeroCard, QFrame#PanelFrame {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 10px;
            }
            QLabel#SectionHeader {
                font-size: 14px;
                font-weight: 700;
                color: #0F172A;
                background: transparent;
            }
            QLabel#MetricPill {
                background-color: #F1F5F9;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 5px 10px;
                font-weight: 700;
                color: #1E293B;
            }
            QLineEdit, QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 7px 10px;
            }
            QLineEdit:focus { border: 1px solid #2563EB; }
            QTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                padding: 10px;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 8px 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #F1F5F9; }
            QPushButton:checked {
                background-color: #F3E8FF;
                border: 2px solid #7C3AED;
                color: #6D28D9;
            }
            QPushButton#ChunkBtn {
                background-color: #F3E8FF;
                border: 1px solid #C084FC;
                color: #6D28D9;
            }
            QPushButton#ChunkBtn:hover { background-color: #E9D5FF; }
            QPushButton#PrimaryBtn {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
            }
            QPushButton#PrimaryBtn:hover { background-color: #1D4ED8; }
            QPushButton:disabled {
                background-color: #E2E8F0;
                color: #94A3B8;
                border: 1px solid #CBD5E1;
            }
        """)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = FileBundlerApp()
    window.show()
    sys.exit(app.exec())