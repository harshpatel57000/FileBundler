import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QColor, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QTextEdit, QLabel, QFileDialog, QMessageBox,
    QSplitter, QFrame
)
from bundler_core import (
    DEFAULT_IGNORE_DIRS, is_ai_essential_file,
    scan_project_metrics, bundle_selected_files
)


class InteractiveAsciiTree(QTextEdit):
    """
    Renders the project hierarchy in one clean, fully-expanded ASCII view
    (├──, └──, │) with (words / tokens) on every line.
    Supports live search filtering and purple selection highlighting.
    """
    def __init__(self, parent_window):
        super().__init__()
        self.parent_window = parent_window
        self.setReadOnly(True)
        self.setLineWrapMode(QTextEdit.NoWrap)
        self.setFont(QFont("Consolas", 10))
        self.setCursor(Qt.PointingHandCursor)

        # Master list of all rows and currently displayed (filtered) rows
        self.all_rows: list[dict] = []
        self.visible_rows: list[dict] = []
        self.search_query: str = ""

    def build_rows(self, root_path: Path, valid_files: list[Path], file_stats: dict[Path, tuple[int, int]]):
        self.all_rows.clear()
        self.visible_rows.clear()
        if not root_path:
            self.clear()
            return

        folder_totals: dict[Path, list[int]] = {}
        for fpath, (w, t) in file_stats.items():
            for parent in fpath.parents:
                if root_path == parent or root_path in parent.parents:
                    totals = folder_totals.setdefault(parent, [0, 0])
                    totals[0] += w
                    totals[1] += t

        rw, rt = folder_totals.get(root_path, [0, 0])
        self.all_rows.append({
            "prefix": "",
            "name_label": f"{root_path.name}/",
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
                    self.all_rows.append({
                        "prefix": prefix + connector,
                        "name_label": entry.name,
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
            # Show matching files/folders plus their parent folders so hierarchy stays clear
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


class CodeBundlerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CodeBundler — Project Code Extractor")
        self.resize(1220, 780)

        self.root_path: Path | None = None
        self.valid_files: list[Path] = []
        self.skipped_count: int = 0
        self.file_stats: dict[Path, tuple[int, int]] = {}
        self.selected_files: set[Path] = set()
        self.current_mode: str = "ai"  # "all", "selected", "ai"
        self.current_output: str = ""

        self.setup_ui()
        self.apply_styles()

    def setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(16, 14, 16, 14)
        main_layout.setSpacing(10)

        # ---------------------------------------------------------
        # ROW 1: Top Folder Path Input (Editable + Enter) + Browse Button
        # ---------------------------------------------------------
        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        self.path_input = QLineEdit()
        self.path_input.setPlaceholderText("Paste folder path & press Enter, or click 'Browse'...")
        self.path_input.returnPressed.connect(self.load_from_path_input)

        self.browse_btn = QPushButton("Browse")
        self.browse_btn.setFixedWidth(120)
        self.browse_btn.clicked.connect(self.browse_folder)

        top_row.addWidget(self.path_input, 1)
        top_row.addWidget(self.browse_btn)
        main_layout.addLayout(top_row)

        # ---------------------------------------------------------
        # ROW 2: 4 Mode & Action Buttons
        # ---------------------------------------------------------
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_all_data = QPushButton("All Data")
        self.btn_all_data.setCheckable(True)
        self.btn_all_data.clicked.connect(lambda: self.set_mode("all"))

        self.btn_selected_file = QPushButton("Selected File")
        self.btn_selected_file.setCheckable(True)
        self.btn_selected_file.clicked.connect(lambda: self.set_mode("selected"))

        self.btn_ai_required = QPushButton("AI Required Code")
        self.btn_ai_required.setCheckable(True)
        self.btn_ai_required.setChecked(True)
        self.btn_ai_required.clicked.connect(lambda: self.set_mode("ai"))

        self.btn_get_code = QPushButton("Get Code")
        self.btn_get_code.setObjectName("PrimaryBtn")
        self.btn_get_code.clicked.connect(self.get_code)

        btn_row.addWidget(self.btn_all_data, 1)
        btn_row.addWidget(self.btn_selected_file, 1)
        btn_row.addWidget(self.btn_ai_required, 1)
        btn_row.addWidget(self.btn_get_code, 1)
        main_layout.addLayout(btn_row)

        # ---------------------------------------------------------
        # ROW 3: Split Main Area
        # ---------------------------------------------------------
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(6)

        # === LEFT PANEL: Folder Name + Tree Search Bar + File Structure + Download Path ===
        left_panel = QFrame()
        left_panel.setObjectName("PanelFrame")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(10, 10, 10, 10)
        left_layout.setSpacing(8)

        self.folder_title_lbl = QLabel("Folder Name: (None)")
        self.folder_title_lbl.setObjectName("SectionHeader")
        left_layout.addWidget(self.folder_title_lbl)

        # Working Search Bar for File/Folder Tree
        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.tree_search_input = QLineEdit()
        self.tree_search_input.setPlaceholderText("Search file or folder name...")
        self.tree_search_input.textChanged.connect(self.on_tree_search_changed)

        self.clear_search_btn = QPushButton("✕")
        self.clear_search_btn.setFixedWidth(34)
        self.clear_search_btn.setToolTip("Clear search")
        self.clear_search_btn.clicked.connect(self.tree_search_input.clear)

        search_row.addWidget(self.tree_search_input, 1)
        search_row.addWidget(self.clear_search_btn)
        left_layout.addLayout(search_row)

        self.mode_hint_lbl = QLabel("Click 'Selected File' above to pick folders/files (Purple = Selected).")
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

        # === RIGHT PANEL: Stats Header + Data See Panel + Bottom Actions ===
        right_panel = QFrame()
        right_panel.setObjectName("PanelFrame")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(10, 10, 10, 10)
        right_layout.setSpacing(8)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)

        self.lbl_included = QLabel("Included File: 0")
        self.lbl_skipped = QLabel("Skipped File: 0")
        self.lbl_words = QLabel("Total Word: 0")
        self.lbl_tokens = QLabel("Total Token: 0")

        for lbl in (self.lbl_included, self.lbl_skipped, self.lbl_words, self.lbl_tokens):
            lbl.setObjectName("MetricPill")
            stats_row.addWidget(lbl)
        stats_row.addStretch()
        right_layout.addLayout(stats_row)

        self.data_panel = QTextEdit()
        self.data_panel.setReadOnly(True)
        self.data_panel.setFont(QFont("Consolas", 10))
        self.data_panel.setPlaceholderText("Select a folder, choose a mode, and click 'Get Code' to view extracted code here...")
        right_layout.addWidget(self.data_panel, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        self.btn_clear = QPushButton("Clear All")
        self.btn_clear.clicked.connect(self.clear_all)

        self.btn_copy_all = QPushButton("Copy All")
        self.btn_copy_all.clicked.connect(self.copy_all_code)

        self.btn_tree_only = QPushButton("Download Tree (.txt)")
        self.btn_tree_only.clicked.connect(self.download_tree_only)

        self.btn_dl_txt = QPushButton("Download .txt")
        self.btn_dl_txt.clicked.connect(lambda: self.download_code("txt"))

        self.btn_dl_md = QPushButton("Download .md")
        self.btn_dl_md.setObjectName("PrimaryBtn")
        self.btn_dl_md.clicked.connect(lambda: self.download_code("md"))

        bottom_row.addWidget(self.btn_clear)
        bottom_row.addWidget(self.btn_copy_all)
        bottom_row.addStretch()
        bottom_row.addWidget(self.btn_tree_only)
        bottom_row.addWidget(self.btn_dl_txt)
        bottom_row.addWidget(self.btn_dl_md)
        right_layout.addLayout(bottom_row)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([430, 750])
        main_layout.addWidget(splitter, 1)

    def apply_styles(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #F8FAFC;
                color: #0F172A;
                font-family: 'Segoe UI', sans-serif;
                font-size: 13px;
            }
            QFrame#PanelFrame {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 8px;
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
            QLineEdit {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 6px;
                padding: 7px 10px;
            }
            QLineEdit:focus {
                border: 1px solid #2563EB;
            }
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
                padding: 7px 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #F1F5F9;
            }
            QPushButton:checked {
                background-color: #F3E8FF;
                border: 2px solid #7C3AED;
                color: #6D28D9;
            }
            QPushButton#PrimaryBtn {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #1D4ED8;
            }
        """)

    # ---------------------------------------------------------
    # FOLDER SCAN, SEARCH & TREE RENDERING
    # ---------------------------------------------------------
    def browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Project Folder")
        if folder:
            self.load_project(folder)

    def load_from_path_input(self):
        raw_path = self.path_input.text().strip().strip('"')
        if raw_path and Path(raw_path).is_dir():
            self.load_project(raw_path)
        else:
            QMessageBox.warning(self, "Invalid Path", "Please enter a valid folder path or click 'Browse'.")

    def load_project(self, folder: str):
        self.root_path = Path(folder).resolve()
        self.path_input.setText(str(self.root_path))
        self.folder_title_lbl.setText(f"Folder Name: {self.root_path.name}")
        self.tree_search_input.clear()

        metrics = scan_project_metrics(folder)
        self.valid_files = metrics["valid_files"]
        self.skipped_count = metrics["skipped_count"]
        self.file_stats = metrics["file_stats"]

        self.lbl_skipped.setText(f"Skipped File: {self.skipped_count}")
        self.ascii_tree.build_rows(self.root_path, self.valid_files, self.file_stats)
        self.set_mode(self.current_mode)

    def get_selected_dirs(self) -> set[Path]:
        selected_dirs: set[Path] = set()
        if self.root_path:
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

        if mode == "selected":
            self.mode_hint_lbl.setText("🟣 Selected File Mode: Click any folder or file name below to toggle selection (Purple = Selected).")
            self.mode_hint_lbl.setStyleSheet("color: #7C3AED; font-weight: 600; font-size: 11.5px;")
        elif mode == "ai":
            self.mode_hint_lbl.setText("⚡ AI Required Code: Purple items will be extracted. Click 'Selected File' to customize manually.")
            self.mode_hint_lbl.setStyleSheet("color: #475569; font-size: 11.5px;")
            if self.root_path:
                self.selected_files = {f for f in self.valid_files if is_ai_essential_file(f, self.root_path)}
        elif mode == "all":
            self.mode_hint_lbl.setText("📦 All Data: All files selected. Click 'Selected File' to customize manually.")
            self.mode_hint_lbl.setStyleSheet("color: #475569; font-size: 11.5px;")
            self.selected_files = set(self.valid_files)

        self.update_tree_highlights()

    def on_ascii_tree_clicked(self, path: Path):
        if self.current_mode != "selected":
            return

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

    # ---------------------------------------------------------
    # GET CODE, TREE EXPORT, STATS & BOTTOM ACTIONS
    # ---------------------------------------------------------
    def get_code(self):
        if not self.root_path:
            QMessageBox.warning(self, "No Folder", "Please select a folder using 'Browse' first.")
            return

        if self.current_mode == "all":
            target_files = self.valid_files
            label = "All Data"
        elif self.current_mode == "ai":
            target_files = [f for f in self.valid_files if is_ai_essential_file(f, self.root_path)]
            label = "AI Required Code"
        else:
            target_files = list(self.selected_files)
            label = "Selected File"

        if not target_files:
            QMessageBox.information(self, "No Files Selected", "Please select at least one file in the tree.")
            return

        res = bundle_selected_files(str(self.root_path), target_files, mode_label=label)
        self.current_output = res["content"]
        self.data_panel.setPlainText(self.current_output)

        self.lbl_included.setText(f"Included File: {res['included_count']}")
        self.lbl_skipped.setText(f"Skipped File: {self.skipped_count}")
        self.lbl_words.setText(f"Total Word: {res['total_words']:,}")
        self.lbl_tokens.setText(f"Total Token: {res['total_tokens']:,}")

    def download_tree_only(self):
        if not self.root_path:
            QMessageBox.warning(self, "No Folder", "Please select a folder using 'Browse' first.")
            return

        tree_lines = [
            f"{row['prefix']}{row['name_label']}{row['stats_label']}"
            for row in self.ascii_tree.visible_rows
        ]
        tree_text = "\n".join(tree_lines)

        self.current_output = tree_text
        self.data_panel.setPlainText(tree_text)
        self.lbl_included.setText(f"Included File: {len(self.valid_files)}")
        self.lbl_words.setText(f"Total Word: {len(tree_text.split()):,}")
        self.lbl_tokens.setText(f"Total Token: {len(tree_text) // 4:,}")

        default_name = f"{self.root_path.name}_structure.txt"
        save_path, _ = QFileDialog.getSaveFileName(self, "Save File Structure", default_name, "Text Files (*.txt)")
        if save_path:
            Path(save_path).write_text(tree_text, encoding="utf-8")
            self.download_path_input.setText(save_path)

    def clear_all(self):
        self.data_panel.clear()
        self.current_output = ""
        self.lbl_included.setText("Included File: 0")
        self.lbl_words.setText("Total Word: 0")
        self.lbl_tokens.setText("Total Token: 0")

    def copy_all_code(self):
        if self.current_output:
            QApplication.clipboard().setText(self.current_output)
            QMessageBox.information(self, "Copied", "Extracted content copied to clipboard!")

    def download_code(self, ext: str):
        if not self.current_output or not self.root_path:
            QMessageBox.warning(self, "No Code", "Click 'Get Code' first before downloading.")
            return

        default_name = f"{self.root_path.name}_code.{ext}"
        file_filter = "Text Files (*.txt)" if ext == "txt" else "Markdown Files (*.md)"
        save_path, _ = QFileDialog.getSaveFileName(self, f"Download .{ext}", default_name, file_filter)
        if save_path:
            Path(save_path).write_text(self.current_output, encoding="utf-8")
            self.download_path_input.setText(save_path)

    def copy_download_path(self):
        path_text = self.download_path_input.text().strip()
        if path_text:
            QApplication.clipboard().setText(path_text)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = CodeBundlerWindow()
    window.show()
    sys.exit(app.exec())