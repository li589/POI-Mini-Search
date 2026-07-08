import os
import sys
import json
import traceback
import uuid
from html import escape
from pathlib import Path
import PyQt5.QtCore as qt_Core
from PyQt5.QtGui import QIcon, QPixmap, QTransform, QFont, QFontMetrics
from PyQt5.QtCore import QCoreApplication, QUrl, QStandardPaths, pyqtSignal, QPoint, QSize, QTimer, pyqtSlot
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QTabWidget,
                             QLineEdit, QPushButton, QHBoxLayout, QVBoxLayout,
                             QToolBar, QListWidget, QListWidgetItem, QProgressBar,
                             QLabel, QDockWidget, QDialog,
                             QDialogButtonBox, QMenu, QAction, 
                             QStyle, QTabBar, QSizePolicy)
from PyQt5.QtWebEngineWidgets import (QWebEngineView, QWebEnginePage,
                                      QWebEngineProfile, QWebEngineSettings,
                                      QWebEngineDownloadItem)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from project_paths import browser_frontend_path, browser_runtime_path, icon_path
from components.browser.media import (
    VideoStreamHandler,
    MediaStreamManager,
    check_media_server,
    start_media_server_if_needed,
    get_media_server_url,
)

LOGO_ICON_PATH = icon_path("Browser-logo.png")
# 默认首页改为媒体测试页面
WELCOME_PAGE_PATH = browser_frontend_path("pages", "media_test.html")
MEDIA_TEST_PAGE_PATH = browser_frontend_path("pages", "media_test.html")
JS_PATCH_PATH = browser_frontend_path("js", "server", "start_server.js")
DRM_DIR_PATH = browser_runtime_path("widevine_cdm")
VIDEO_PATCH_BLOCKED_HOSTS = {
    "bilibili.com",
}
VIDEO_PATCH_ALLOWED_HOSTS = {
    "localhost",
    "127.0.0.1",
}
VIDEO_PATCH_DIRECT_MEDIA_SUFFIXES = (
    ".mp4",
    ".webm",
    ".ogg",
    ".ogv",
    ".mov",
    ".m3u8",
    ".mpd",
    ".m4v",
)
VIDEO_PATCH_SCRIPT_CACHE = None

DOWNLOAD_COMPLETED = getattr(QWebEngineDownloadItem, "DownloadCompleted", 2)
DOWNLOAD_CANCELLED = getattr(QWebEngineDownloadItem, "DownloadCancelled", 3)
DOWNLOAD_INTERRUPTED = getattr(QWebEngineDownloadItem, "DownloadInterrupted", 4)
BROWSER_DEBUG_ENABLED = os.environ.get("MAP_HELP_BROWSER_DEBUG", "0") != "0"
SAFE_RENDER_MODE = os.environ.get("MAP_HELP_BROWSER_SAFE_MODE", "0") != "0"
FORCE_SOFTWARE_OPENGL = (
    os.name == "nt" and os.environ.get("MAP_HELP_BROWSER_FORCE_SOFTWARE_OPENGL", "1" if SAFE_RENDER_MODE else "0") != "0"
)

# Easy WebBroswer Engine

def _debug_log(message: str):
    if not BROWSER_DEBUG_ENABLED:
        return
    print(f"[BrowserDebug] {message}", flush=True)

def _merge_chromium_flags(*flag_groups: str) -> str:
    merged_flags = []
    seen_flags = set()
    for group in flag_groups:
        if not group:
            continue
        for flag in group.split():
            if flag in seen_flags:
                continue
            seen_flags.add(flag)
            merged_flags.append(flag)
    return " ".join(merged_flags)


def _build_chromium_flags() -> str:
    flags = [
        "--enable-media-stream",
        "--enable-features=FFmpegDemuxer",
        "--disable-features=UseChromeOSDirectVideoDecoder,CalculateNativeWinOcclusion",
        "--enable-logging=stderr",
        "--v=1",
        "--autoplay-policy=no-user-gesture-required",
    ]
    if SAFE_RENDER_MODE:
        flags.extend(
            [
                "--disable-accelerated-2d-canvas",
                "--disable-gpu",
            ]
        )
    if DRM_DIR_PATH.exists():
        flags.extend(
            [
                "--enable-widevine",
                f"--widevine-cdm-path={DRM_DIR_PATH}",
                "--widevine-cdm-version=latest",
            ]
        )
    return " ".join(flags)


def _should_inject_video_patch(target_url: QUrl) -> bool:
    if target_url.isEmpty():
        return False
    if target_url.isLocalFile():
        return True
    if target_url.scheme().lower() not in {"http", "https"}:
        return False

    host = target_url.host().lower()
    for blocked_host in VIDEO_PATCH_BLOCKED_HOSTS:
        if host == blocked_host or host.endswith(f".{blocked_host}"):
            return False
    if host in VIDEO_PATCH_ALLOWED_HOSTS:
        return True
    path = target_url.path().lower()
    return path.endswith(VIDEO_PATCH_DIRECT_MEDIA_SUFFIXES)


def _load_video_patch_script() -> str:
    global VIDEO_PATCH_SCRIPT_CACHE
    if VIDEO_PATCH_SCRIPT_CACHE is None:
        with open(JS_PATCH_PATH, "r", encoding="utf-8") as file:
            VIDEO_PATCH_SCRIPT_CACHE = file.read()
    return VIDEO_PATCH_SCRIPT_CACHE


def _format_bytes(value: int) -> str:
    if value is None or value < 0:
        return "--"
    size = float(value)
    units = ["B", "KB", "MB", "GB", "TB"]
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024.0


os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = _merge_chromium_flags(
    os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", ""),
    _build_chromium_flags(),
)


def ensure_application(standalone=False):
    """按需创建 QApplication，避免在模块导入时提前初始化 Qt。"""
    app = QApplication.instance()
    if app is not None:
        app.setQuitOnLastWindowClosed(standalone)
        return app

    QCoreApplication.setAttribute(
        qt_Core.Qt.AA_EnableHighDpiScaling
    )
    QCoreApplication.setAttribute(
        qt_Core.Qt.AA_UseHighDpiPixmaps
    )
    if FORCE_SOFTWARE_OPENGL:
        QCoreApplication.setAttribute(qt_Core.Qt.AA_UseSoftwareOpenGL)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(standalone)
    app.setWindowIcon(QIcon(str(LOGO_ICON_PATH)))
    return app

############################其它组件############################
class BrowserQuitDialog(QDialog): # 确定是否退出浏览器
    def __init__(self, main_window):
        super().__init__()
        self.setWindowTitle("关闭")
        self.setGeometry(500, 300, 250, 155)
        self.setWindowModality(qt_Core.Qt.ApplicationModal)
        self.main_window = main_window
        self.label = QLabel("您确定要退出吗？")
        self.label.setAlignment(qt_Core.Qt.AlignCenter)
        self.button_box = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No,
                                           qt_Core.Qt.Horizontal, self)
        self.setWindowFlags(self.windowFlags() & ~qt_Core.Qt.WindowContextHelpButtonHint)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        self.setLayout(QVBoxLayout())
        self.layout().addWidget(self.label)
        self.layout().addWidget(self.button_box)
        self.setStyleSheet("""
            QDialog {
                background: #F5F7FB;
                border: 1px solid #D9E1EC;
                border-radius: 14px;
            }
            QLabel {
                color: #1F2937;
                font-size: 14px;
                padding: 12px 4px 4px 4px;
            }
            QDialogButtonBox QPushButton {
                min-width: 84px;
                min-height: 34px;
                border: 1px solid #C9D4E5;
                border-radius: 10px;
                background: white;
                color: #1F2937;
                padding: 0 14px;
            }
            QDialogButtonBox QPushButton:hover {
                background: #EAF2FF;
                border-color: #7AA2F7;
            }
        """)
        
class DevDockWidget(QDockWidget): # 开发者模式
    def __init__(self, title, parent=None, dev_webVeiw=None):
        super().__init__(title, parent)
        self.dev_webVeiw = dev_webVeiw
        if dev_webVeiw:
            self.setWidget(dev_webVeiw)
        self.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetFloatable)
        # 设置关闭按钮的样式
        DevDock_style = """
            QDockWidget::title {
                background: #C3CBCE;         
                color: black solid;           
                border: 1px solid #71717B;   
                border-radius: 1px;          
            }
            QDockWidget::close-button {
                background-color: #E2E1E6;
                border: 1px solid #E6EDF3;
                border-radius: 2px;
                color: white;
                font-size: 14px;
                font-weight: bold;
                padding: 0.1px 2.5px;
            }
            QDockWidget::close-button:hover {
                background-color: #D32C3E;
                border: 1px solid #D32C3E;
            }
            QDockWidget::float-button {
                background-color: #E2E1E6;
                border: 1px solid #7F7E84;
                border-radius: 2px;
                color: white;
                font-size: 14px;
                font-weight: bold;
                padding: 0.1px 2.5px;
            }
        """
        self.setStyleSheet(DevDock_style)
    def closeEvent(self, event):
        self.close()
        self.deleteLater()
        return super().closeEvent(event)

############################下载模块############################
class DownloadManager(QWidget): # 下载管理器
    def __init__(self, parent=None):
        super().__init__(parent)
        self.main_window = parent if parent is not None else None
        self.downloads = []

        # 设置默认下载路径
        # Linux：/home/username/Downloads
        # MacOS：~/Downloads
        # Windows：C:\Users\username\Downloads
        self.download_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)

        # UI
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(12, 12, 12, 12)
        self.layout.setSpacing(8)

        self.header_label = QLabel("下载管理")
        self.header_label.setStyleSheet("font-size: 15px; font-weight: 600; color: #0F172A;")
        self.summary_label = QLabel("暂无下载任务")
        self.summary_label.setStyleSheet("font-size: 11px; color: #64748B;")
        self.path_label = QLabel(f"保存目录: {self.download_dir}")
        self.path_label.setWordWrap(True)
        self.path_label.setStyleSheet("font-size: 11px; color: #64748B;")

        self.download_list = QListWidget()
        self.download_list.setSpacing(6)
        self.download_list.setStyleSheet("""
            QListWidget {
                background: transparent;
                border: none;
                outline: none;
            }
            QListWidget::item {
                border: none;
                background: transparent;
            }
        """)

        self.empty_state = QLabel("下载任务会显示在这里\n支持查看进度、暂停与取消")
        self.empty_state.setAlignment(qt_Core.Qt.AlignCenter)
        self.empty_state.setStyleSheet("""
            QLabel {
                color: #64748B;
                background: rgba(255, 255, 255, 0.78);
                border: 1px dashed #D6DEE8;
                border-radius: 10px;
                padding: 16px 14px;
                font-size: 12px;
                line-height: 1.6;
            }
        """)

        self.layout.addWidget(self.header_label)
        self.layout.addWidget(self.summary_label)
        self.layout.addWidget(self.path_label)
        self.layout.addWidget(self.empty_state)
        self.layout.addWidget(self.download_list, 1)
        self.setStyleSheet("""
            DownloadManager {
                background: #F5F7FA;
            }
        """)
        self.refresh_summary()
        self._sync_empty_state()

    def setPath(self, path):
        """ 设置下载路径 """
        if not path:
            return
        self.download_dir = path
        self.path_label.setText(f"保存目录: {self.download_dir}")
        for widget in self.downloads:
            if widget.download.state() not in {DOWNLOAD_COMPLETED, DOWNLOAD_CANCELLED, DOWNLOAD_INTERRUPTED}:
                widget.download_dir = path
                widget.refresh_meta()
        self.refresh_summary()

    def add_download(self, download_item:QWebEngineDownloadItem):
        """ 添加新的下载任务 """
        item = QListWidgetItem()
        widget = DownloadItemWidget(download_item, self.download_dir, self)
        item.setSizeHint(widget.sizeHint())
        self.download_list.insertItem(0, item)
        self.download_list.setItemWidget(item, widget)
        self.downloads.insert(0, widget)
        self.refresh_summary()
        self._sync_empty_state()

    def refresh_summary(self):
        total = len(self.downloads)
        active = sum(not widget.is_finished for widget in self.downloads)
        completed = sum(widget.is_completed for widget in self.downloads)
        if total == 0:
            self.summary_label.setText("暂无下载任务")
        else:
            self.summary_label.setText(f"{total} 项任务  |  进行中 {active}  |  已完成 {completed}")
        self.path_label.setText(f"保存目录: {self.download_dir}")

    def _sync_empty_state(self):
        is_empty = len(self.downloads) == 0
        self.empty_state.setVisible(is_empty)
        self.download_list.setVisible(not is_empty)

class DownloadManagerDockWidget(QDockWidget): # 下载UI框架
    visibility = pyqtSignal(bool)
    def __init__(self, title:str, parent=None, target_widget=None):
        super().__init__(title, parent)
        self.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        if target_widget:
            self.setWidget(target_widget)
        self.visibilityChanged.connect(self.send_visible)
        self.setMinimumWidth(320)
        self.setStyleSheet("""
            QDockWidget {
                background: #F5F7FA;
                border-left: 1px solid #E6EBF2;
            }
            QDockWidget::title {
                text-align: left;
                padding: 9px 12px;
                background: #F8FAFC;
                color: #111827;
                border-bottom: 1px solid #E6EBF2;
                font-weight: 600;
            }
        """)

    def send_visible(self):
        self.visibility.emit(self.isVisible())
        
class DownloadItemWidget(QWidget): # 每条下载项
    def __init__(self, download:QWebEngineDownloadItem, download_dir, parent=None):
        super().__init__(parent)
        self.download = download
        self.download_dir = download_dir
        self.download_manager = parent if parent is not None else None
        self.main_window = self.download_manager.main_window if self.download_manager is not None else None
        self.received_bytes = 0
        self.total_bytes = 0
        self.is_finished = False
        self.is_completed = False
        self._meta_full_text = ""
        self._accepted = False

        # UI
        self.setMinimumHeight(76)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(10, 8, 10, 8)
        self.layout.setSpacing(5)
        self.setStyleSheet("""
            DownloadItemWidget {
                background: rgba(255, 255, 255, 0.92);
                border: 1px solid #E6EBF2;
                border-radius: 9px;
            }
            QLabel {
                color: #0F172A;
            }
        """)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.label = QLabel(self.get_filename())
        self.label.setMinimumWidth(140)
        self.label.setStyleSheet("font-size: 12px; font-weight: 600;")
        self.status_label = QLabel("准备下载")
        self.status_label.setAlignment(qt_Core.Qt.AlignCenter)
        self.status_label.setFixedHeight(16)
        self.status_label.setStyleSheet("""
            QLabel {
                min-width: 44px;
                padding: 0 2px;
                background: transparent;
                color: #64748B;
                font-size: 10px;
                font-weight: 500;
            }
        """)
        top_row.addWidget(self.label, 1)
        top_row.addWidget(self.status_label, 0)

        self.meta_label = QLabel()
        self.meta_label.setWordWrap(False)
        self.meta_label.setStyleSheet("font-size: 10px; color: #94A3B8;")

        self.progress = QProgressBar()
        self.progress.setStyleSheet("""
            QProgressBar {
                height: 5px;
                border: none;
                border-radius: 2px;
                background: #E9EEF5;
                text-align: center;
            }
            QProgressBar::chunk {
                border-radius: 2px;
                background-color: #6B8FD6;
            }
        """)
        self.progress.setTextVisible(False)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(6)
        self.info_label = QLabel("等待连接...")
        self.info_label.setStyleSheet("font-size: 10px; color: #64748B;")
        self.pause_btn = QPushButton("暂停")
        self.pause_btn.setFixedSize(50, 22)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setFixedSize(50, 22)
        button_style = """
            QPushButton {
                border: none;
                border-radius: 5px;
                background: #F1F5F9;
                color: #475569;
                padding: 0 6px;
                font-size: 10px;
                font-weight: 500;
            }
            QPushButton:hover {
                background: #E9EEF5;
                color: #1E293B;
            }
            QPushButton:disabled {
                background: #F8FAFC;
                color: #94A3B8;
            }
        """
        self.pause_btn.setStyleSheet(button_style)
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                border: none;
                border-radius: 5px;
                background: #F8FAFC;
                color: #94A3B8;
                padding: 0 6px;
                font-size: 10px;
                font-weight: 500;
            }
            QPushButton:hover {
                background: #F1F5F9;
                color: #475569;
            }
            QPushButton:disabled {
                background: #FAFBFC;
                color: #CBD5E1;
            }
        """)

        bottom_row.addWidget(self.info_label, 1)
        bottom_row.addWidget(self.pause_btn, 0)
        bottom_row.addWidget(self.cancel_btn, 0)

        self.layout.addLayout(top_row)
        self.layout.addWidget(self.meta_label)
        self.layout.addWidget(self.progress)
        self.layout.addLayout(bottom_row)
        
        self.download.downloadProgress.connect(self.update_progress)
        self.download.finished.connect(self.on_finished)
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.cancel_btn.clicked.connect(self.cancel)

        # 开始下载
        self.refresh_meta()
        self.start_download()
    
    def get_filename(self):
        path = self.download.path()
        if path:
            return os.path.basename(path)
        return self.download.suggestedFileName() or "未命名文件"

    def refresh_meta(self):
        target_path = os.path.join(self.download_dir, self.get_filename())
        self._meta_full_text = f"保存到: {target_path}"
        self.meta_label.setToolTip(self._meta_full_text)
        self._apply_meta_text()
    
    def start_download(self):
        if self._accepted:
            return
        path = os.path.join(self.download_dir, self.get_filename())
        print(f"Info: start_download -> Starting download item: {path}")
        os.makedirs(self.download_dir, exist_ok=True)
        self.download.setPath(path)
        self.refresh_meta()
        self.info_label.setText("0 B / --")
        self.download.accept()
        self._accepted = True
    
    def update_progress(self, received, total):
        self.received_bytes = received
        self.total_bytes = total
        if total > 0:
            self.progress.setValue(int(100 * received / total))
            self.info_label.setText(f"{_format_bytes(received)} / {_format_bytes(total)}")
        else:
            self.info_label.setText(f"{_format_bytes(received)} / --")
        if not self.download.isPaused() and not self.is_finished:
            self._set_status("下载中", "#475569")
        if self.download_manager is not None:
            self.download_manager.refresh_summary()
    
    def toggle_pause(self):
        if self.is_finished:
            return
        if self.download.isPaused():
            self.download.resume()
            self.pause_btn.setText("暂停")
            self._set_status("下载中", "#475569")
        else:
            self.download.pause()
            self.pause_btn.setText("继续")
            self._set_status("已暂停", "#B45309")
        if self.download_manager is not None:
            self.download_manager.refresh_summary()
    
    def cancel(self):
        if self.is_finished:
            return
        self.download.cancel()
        if self.main_window is not None:
            self.main_window._untrack_download(self.download)
        self._set_status("已取消", "#94A3B8")
        self.pause_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        self.info_label.setText("下载已取消")
        self.is_finished = True
        self.is_completed = False
        if self.download_manager is not None:
            self.download_manager.refresh_summary()
    
    def on_finished(self):
        state = self.download.state()
        if self.main_window is not None:
            self.main_window._untrack_download(self.download)

        self.is_finished = True
        self.pause_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)

        if state == DOWNLOAD_COMPLETED:
            self.is_completed = True
            self.progress.setValue(100)
            self.info_label.setText(f"{_format_bytes(self.total_bytes or self.received_bytes)} / 已完成")
            self._set_status("完成", "#2563EB")
        elif state == DOWNLOAD_CANCELLED:
            self.is_completed = False
            self.info_label.setText("下载已取消")
            self._set_status("已取消", "#94A3B8")
        else:
            self.is_completed = False
            self.info_label.setText("下载中断，请重试")
            self._set_status("中断", "#DC2626")

        if self.download_manager is not None:
            self.download_manager.refresh_summary()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_meta_text()

    def _apply_meta_text(self):
        if not self._meta_full_text:
            self.meta_label.clear()
            return
        metrics = QFontMetrics(self.meta_label.font())
        available_width = max(self.meta_label.width(), 120)
        self.meta_label.setText(
            metrics.elidedText(self._meta_full_text, qt_Core.Qt.ElideMiddle, available_width)
        )

    def _set_status(self, text: str, foreground: str):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"""
            QLabel {{
                min-width: 44px;
                padding: 0 2px;
                background: transparent;
                color: {foreground};
                font-size: 10px;
                font-weight: 500;
            }}
        """)

class DownloadStartDialog(QDialog): # 确定是否启动下载，并设置下载位置
    download_path = pyqtSignal(str)
    def __init__(self, download:QWebEngineDownloadItem, default_path=None):
        super().__init__()
        self.setWindowTitle("开始下载")
        self.setWindowModality(qt_Core.Qt.ApplicationModal)
        self.download = download
        self.setMinimumWidth(420)
        file_name = os.path.basename(self.download.path()) or self.download.suggestedFileName() or "未命名文件"
        self.label = QLabel(f"即将下载: {file_name}")
        self.label.setAlignment(qt_Core.Qt.AlignLeft)
        self.label.setWordWrap(True)
        self.line_edit = QLineEdit(os.path.join(default_path) if default_path else "")
        self.line_edit.setReadOnly(False)
        self.line_edit.setPlaceholderText("输入保存目录")
        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                           qt_Core.Qt.Horizontal, self)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(18, 18, 18, 18)
        self.layout().setSpacing(12)
        self.layout().addWidget(self.label)
        self.layout().addWidget(self.line_edit)
        self.layout().addWidget(self.button_box)
        self.setStyleSheet("""
            QDialog {
                background: #F8FAFC;
                border: 1px solid #D9E2EC;
                border-radius: 14px;
            }
            QLabel {
                color: #0F172A;
                font-size: 13px;
                font-weight: 600;
            }
            QLineEdit {
                min-height: 38px;
                border: 1px solid #CBD5E1;
                border-radius: 12px;
                padding: 0 12px;
                background: white;
            }
            QLineEdit:focus {
                border-color: #60A5FA;
            }
            QDialogButtonBox QPushButton {
                min-width: 84px;
                min-height: 34px;
                border: 1px solid #CBD5E1;
                border-radius: 10px;
                background: white;
                color: #1F2937;
                padding: 0 14px;
            }
            QDialogButtonBox QPushButton:hover {
                background: #EFF6FF;
                border-color: #93C5FD;
            }
        """)

    def accept(self):
        self.download_path.emit(self.line_edit.text())
        super().accept()
    
    def reject(self):
        super().reject()

############################核心模块############################
class BrowserWebPage(QWebEnginePage):
    def __init__(self, profile: QWebEngineProfile, parent=None):
        super().__init__(profile, parent)

class WebView(QWebEngineView): # 单页面核心渲染引擎
    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self._dev_tools = None  # type: QWebEngineView
        self._dev_tools_dock = None  # type: QDockWidget
        self.profile = main_window.profile
        self.setPage(BrowserWebPage(self.profile, self))

        # 相关设置
        QWebEngineSettings.globalSettings().setAttribute(
            QWebEngineSettings.Accelerated2dCanvasEnabled, not SAFE_RENDER_MODE
        )
        settings = self.settings()
        settings.setAttribute(settings.JavascriptCanOpenWindows, True)
        settings.setAttribute(settings.JavascriptEnabled, True)
        settings.setAttribute(settings.PluginsEnabled, True)  # 启用插件
        settings.setAttribute(settings.FullScreenSupportEnabled, True)  # 全屏支持
        settings.setAttribute(settings.PlaybackRequiresUserGesture, False) # 自动播放
        settings.setAttribute(QWebEngineSettings.ScreenCaptureEnabled, True)
        settings.setAttribute(QWebEngineSettings.AllowRunningInsecureContent, True)  # 启用不安全内容
        settings.setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebGLEnabled, not SAFE_RENDER_MODE)
        
        self.page().fullScreenRequested.connect(self.__fullscreen_requested) # 处理全屏请求
        self.page().featurePermissionRequested.connect(self.__handle_permission) # 处理权限请求（摄像头/麦克风等）
        self.page().loadFinished.connect(self.__load_finished) # 处理页面加载完成
        self.page().windowCloseRequested.connect(self.__handle_window_close_requested)
        self.renderProcessTerminated.connect(self.__handle_render_process_terminated)
        # 禁用 Content Security Policy 检查
        # self.page().runJavaScript(
        #     """
        #     const cspMeta = document.querySelector('meta[http-equiv="Content-Security-Policy"]');
        #     if (cspMeta) {
        #         cspMeta.remove();
        #     }
        #     """
        # )
        # 启用属性
        profile = self.profile
        profile.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        profile.settings().setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        profile.settings().setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        profile.settings().setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, True)
        profile.settings().setAttribute(
            QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled,
            not SAFE_RENDER_MODE,
        )
        profile.settings().setAttribute(
            QWebEngineSettings.WebAttribute.WebGLEnabled,
            not SAFE_RENDER_MODE,
        )
        self.customContextMenuRequested.connect(self.contextMenuEvent)

    def __load_finished(self, ok):
        current_url = self.url()
        if not ok:
            return
        if not _should_inject_video_patch(current_url):
            return

        # 仅在允许的页面注入媒体补丁，避免对复杂站点进行高风险全局篡改。
        media_server_url = getattr(self.main_window, "media_server_url", get_media_server_url())
        prefix = f"window.__qtMediaServer = {json.dumps(media_server_url)};"
        self.page().runJavaScript(prefix + _load_video_patch_script())

    def __fullscreen_requested(self, request):
        """处理HTML5全屏请求"""
        request.accept()
        if request.toggleOn():
            self.main_window.showFullScreen()
        else:
            self.main_window.showNormal()
    def __handle_permission(self, origin, feature):
        """自动允许常见媒体权限"""
        if feature in [QWebEnginePage.MediaAudioCapture,
                      QWebEnginePage.MediaVideoCapture,
                      QWebEnginePage.MediaAudioVideoCapture]:
            self.page().setFeaturePermission(
                origin, 
                feature, 
                QWebEnginePage.PermissionGrantedByUser
            )
        else:
            self.page().setFeaturePermission(
                origin,
                feature,
                QWebEnginePage.PermissionDeniedByUser
            )
    def __handle_window_close_requested(self):
        return

    def __handle_render_process_terminated(self, termination_status, exit_code):
        failed_url = self.url().toString()
        _debug_log(
            "renderProcessTerminated -> "
            f"view={id(self)} status={termination_status}, exit_code={exit_code}, url={failed_url}"
        )
        fallback_html = f"""
        <html>
            <body style="font-family: Microsoft YaHei, Arial; padding: 20px;">
                <h3>页面渲染进程已退出</h3>
                <p>当前页面：{escape(failed_url or 'about:blank')}</p>
                <p>已阻止浏览器窗口继续连带关闭，请返回或重新打开页面。</p>
            </body>
        </html>
        """
        QTimer.singleShot(0, lambda: self.setHtml(fallback_html))
    # def __create_adjust_icon(self, icon_path, angle=0, width=16, height=16):
    #     if isinstance(icon_path, QIcon):
    #         icon_path = icon_path.pixmap(width, height)
    #     pixmap = QPixmap(icon_path)
    #     pixmap = pixmap.transformed(QTransform().rotate(angle))
    #     return QIcon(pixmap)
    
    def __show_context_menu(self, context_info:dict, global_pos:QPoint):
        """根据获取的信息显示菜单"""
        rightKey_menu = QMenu(self)
        if context_info is None:
            context_info = {
                'linkUrl': None,
                'mediaUrl': None,
                'selectedText': None
            }

        # 链接菜单项
        if context_info['linkUrl']:
            url = QUrl(context_info['linkUrl'])
            copy_action = QAction("复制链接地址", self)
            copy_action.triggered.connect(lambda: QApplication.clipboard().setText(url.toString()))
            rightKey_menu.addAction(copy_action)

            open_action = QAction("在新标签页打开", self)
            open_action.triggered.connect(lambda: self.main_window.create_new_tab(url))
            rightKey_menu.addAction(open_action)

        # 媒体菜单项
        if context_info['mediaUrl']:
            media_url = QUrl(context_info['mediaUrl'])
            save_action = QAction("另存媒体文件", self)
            save_action.triggered.connect(lambda: self.main_window._handle_media_save(media_url))
            rightKey_menu.addAction(save_action)

        # 文本选择菜单项
        if context_info['selectedText']:
            copy_text_action = QAction("复制选中文本", self)
            copy_text_action.triggered.connect(lambda: QApplication.clipboard().setText(context_info['selectedText']))
            rightKey_menu.addAction(copy_text_action)

        # 默认菜单
        arrow_action_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_CommandLink)
        back_action = QAction(self.main_window.create_adjust_icon(arrow_action_icon, 180, 18, 18), "后退", self)
        back_action.triggered.connect(self.back)
        rightKey_menu.addAction(back_action)
        forward_action = QAction(self.main_window.create_adjust_icon(arrow_action_icon, 0, 18, 18), "向前", self)
        forward_action.triggered.connect(self.forward)
        rightKey_menu.addAction(forward_action)
        reload_action_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload)
        reload_action = QAction(self.main_window.create_adjust_icon(reload_action_icon, 0, 17, 17), "刷新", self)
        reload_action.triggered.connect(self.reload)
        rightKey_menu.addAction(reload_action)
        
        rightKey_menu.addSeparator()
        
        inspect_action_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView)
        inspect_action = QAction(self.main_window.create_adjust_icon(inspect_action_icon, 0, 17, 17), "检查元素", rightKey_menu)
        inspect_action.triggered.connect(self.open_dev_tools)
        rightKey_menu.addAction(inspect_action)
        
        rightKey_menu.exec_(global_pos)
    def __get_context_info(self, pos, global_pos):
        """通过JavaScript获取上下文信息"""
        
        script = """
            (function() {
                const element = document.elementFromPoint(%d, %d);
                const result = {
                    linkUrl: null,
                    mediaUrl: null,
                    selectedText: window.getSelection().toString()
                };

                // 获取链接信息
                let currentElement = element;
                while (currentElement) {
                    if (currentElement.tagName === 'A') {
                        result.linkUrl = currentElement.href;
                        break;
                    }
                    currentElement = currentElement.parentElement;
                }

                // 获取媒体信息
                if (element.tagName === 'VIDEO' || element.tagName === 'AUDIO') {
                    result.mediaUrl = element.currentSrc || element.src;
                }

                return result;
            })()
        """ % (pos.x(), pos.y())
        self.page().runJavaScript(script, lambda result: self.__show_context_menu(result, global_pos))
    def contextMenuEvent(self, request):
        print(f"Info: contextMenuEvent -> request: {request}")
        self.__get_context_info(request.pos(), request.globalPos())

    def submit_download(self, file:QWebEngineDownloadItem):
        """提交下载任务"""
        self.main_window._handle_profile_download_requested(file)
        
    def createWindow(self, type):
        """新窗口创建"""
        if type == QWebEnginePage.WebBrowserTab:
            return self.main_window.create_new_tab()
        elif type == QWebEnginePage.WebBrowserWindow:
            # Reuse the current browser window as a new tab to avoid unstable popup windows.
            return self.main_window.create_new_tab()
        return super().createWindow(type)

    def open_dev_tools(self):
        if not self._dev_tools:
            # 创建开发者工具实例
            self._dev_tools = QWebEngineView()
            self._dev_tools.page().setInspectedPage(self.page())
            self._dev_tools_dock = DevDockWidget("开发者工具", self, self._dev_tools)
            
            # 添加关闭时清理资源的逻辑
            def cleanup():
                self._dev_tools.page().setInspectedPage(None)
                self._dev_tools.deleteLater()
                self._dev_tools = None
                self._dev_tools_dock = None
            self._dev_tools_dock.destroyed.connect(cleanup)
            
            self.main_window.addDockWidget(qt_Core.Qt.BottomDockWidgetArea, self._dev_tools_dock)
        else:
            # 如果已经存在则显示
            self._dev_tools_dock.show()
            self._dev_tools_dock.raise_()

    def pause_all_media(self):
        # 执行 JavaScript 代码暂停所有媒体播放
        self.page().runJavaScript(
            """
            var videos = document.querySelectorAll('video');
            for (var i = 0; i < videos.length; i++) {
                videos[i].pause();
            }
            var audios = document.querySelectorAll('audio');
            for (var i = 0; i < audios.length; i++) {
                audios[i].pause();
            }
            """
        )
    def hideEvent(self, event):
        return super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
    def stop(self):
        try:
            self.pause_all_media()
            super().stop()
        except Exception as e:
            _debug_log(f"stop exception -> {e}\n{traceback.format_exc()}")

class BrowserTab(QWidget): # 管理单页面
    title_changed = pyqtSignal(str, str)  # (uuid, title)
    url_changed = pyqtSignal(str, QUrl)   # (uuid, url)
    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.webview = WebView(main_window, self)
        self.uuid = uuid.uuid4().hex
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.webview)
        self.setLayout(layout)

        self.webview.titleChanged.connect(self.__handle_title_change)
        self.webview.urlChanged.connect(self.__handle_url_change)
    @pyqtSlot(str)
    def __handle_title_change(self, title):
        self.title_changed.emit(self.uuid, title)
    @pyqtSlot(QUrl)
    def __handle_url_change(self, url):
        self.url_changed.emit(self.uuid, url)

    def stop(self):
        self.webview.stop()
        self.webview.page().deleteLater() 
        self.webview.deleteLater()
    
class BrowserTabWidget(QTabWidget): # 管理多Tab页面
    class TabCloseButton(QPushButton):
        def __init__(self, parent:BrowserTab=None):
            super().__init__(parent)
            self.parent = parent

            self.setEnabled(True)
            self.setText("×")
            self.setFixedSize(16, 16)
            self.set_style()
        
        def set_style(self):
            self.setStyleSheet(
                "QPushButton {background-color: transparent; color: #94A3B8; border: none; border-radius: 8px; font-size: 12px;}"
                "QPushButton:hover {background-color: #F1F5F9; color: #475569;}"
                "QPushButton:pressed {background-color: #E2E8F0; color: #334155;}"
            )

    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.tabs_id_dict = {}
        self.setMovable(True)
        self.setTabsClosable(False)
        self.setDocumentMode(True)
        self.set_tab_style()
        self.set_outside_widget()

        self.tabBar().tabMoved.connect(self.tabMoved)
    
    def __format_title(self, title:str) -> str:
        """统一格式化标题"""
        display_title = title.strip() if title else "新标签页"
        if len(display_title) > 15:
            return display_title[:15] + "..."
        return display_title
    def __from_tabid_to_index(self, uuid) -> int | None:
        if uuid in self.tabs_id_dict:
            webviewTab = self.tabs_id_dict[uuid]["BrowserTab"]
            return self.indexOf(webviewTab)
        else:
            return None
    def __update_title(self, tab_id:str, title:str):
        """处理单个标签页的标题变更"""
        if tab_id in self.tabs_id_dict:
            index = self.__from_tabid_to_index(tab_id)
            self.setTabText(index, self.__format_title(title))
            self.tabs_id_dict[tab_id]["title"] = title

    def __update_url(self, tab_id:str, url:QUrl):
        """处理单个标签页的URL变更"""
        print(f"Info: __update_url -> 更新网址：{url.toString()}")
        if tab_id in self.tabs_id_dict:
            if self.currentIndex() == self.tabs_id_dict[tab_id]["index"]:
                self.main_window.url_bar.setText(url.toString())
            else:
                target_index = self.__from_tabid_to_index(tab_id)
                self.tabs_id_dict[tab_id]["index"] = target_index
                if self.currentIndex() == self.tabs_id_dict[tab_id]["index"]:
                    self.main_window.url_bar.setText(url.toString())
    
    def set_tab_style(self, style=None):
        self.setTabShape(QTabWidget.TabShape.Rounded)
        self.style = style
        if style:
            self.setStyleSheet(self.style)
        else:
            self.style ="""
            QTabWidget::tab-bar {
                left: 8px;
            }
            QTabBar::tab {
                min-height: 16px;
                background: rgba(255, 255, 255, 0.78);
                color: #64748B;
                padding: 6px 13px;
                margin-right: 4px;
                border: 1px solid #E5EAF1;
                border-radius: 9px;
            }
            QTabBar::tab:selected {
                background: white;
                color: #0F172A;
                border: 1px solid #CBD8E6;
                font-weight: 600;
            }
            QTabBar::tab:hover:!selected {
                background: rgba(255, 255, 255, 0.9);
                color: #475569;
            }
        """
        self.setStyleSheet(self.style)
    def set_outside_widget(self):
        self.Labs_HBoxLayout = QHBoxLayout()
        self.Labs_HBoxLayout.setSpacing(4)
        self.Labs_HBoxLayout.setContentsMargins(0, 0, 8, 3)
        self.Labs_HBoxLayout.setAlignment(qt_Core.Qt.AlignVCenter | qt_Core.Qt.AlignRight)
        self.new_tab_btn = QPushButton("+")
        self.new_tab_btn.setFont(QFont("Arial", 10))
        self.new_tab_btn.setFixedSize(24, 24)
        self.new_tab_btn.setToolTip("新建标签页")
        self.Labs_HBoxLayout.addWidget(self.new_tab_btn)
        
        self.download_btn = QPushButton("DL")
        self.download_btn.setFont(QFont("Arial", 8, QFont.Bold))
        self.download_btn.setFixedSize(28, 24)
        self.download_btn.setToolTip("切换下载管理器")
        self.Labs_HBoxLayout.addWidget(self.download_btn)
        self.corner_widget = QWidget()
        self.corner_widget.setLayout(self.Labs_HBoxLayout)
        self.corner_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        button_style = """
            QPushButton {
                border: 1px solid #E4EAF1;
                border-radius: 8px;
                background: rgba(255, 255, 255, 0.82);
                color: #475569;
            }
            QPushButton:hover {
                background: white;
                border-color: #D5DEE9;
                color: #0F172A;
            }
        """
        self.new_tab_btn.setStyleSheet(button_style)
        self.download_btn.setStyleSheet(button_style)
        self.setCornerWidget(self.corner_widget, qt_Core.Qt.TopRightCorner)

    def add_tab(self, new_tab:BrowserTab, title=None, description=None, insert_index=None) -> int:
        title_text = title if title else "新标签页"
        if insert_index is None or insert_index < 0 or insert_index > self.count():
            index = self.addTab(new_tab, title_text)
        else:
            index = self.insertTab(insert_index, new_tab, title_text)
        tab_id = new_tab.uuid
        self.tabs_id_dict[tab_id] = {
            "index": index,
            "BrowserTab": new_tab,
            "title": title,
            "description": description,
            "stop_flag": False
        }
        new_tab.title_changed.connect(self.__update_title)
        new_tab.url_changed.connect(self.__update_url)
        close_button = self.TabCloseButton(new_tab)
        close_button.clicked.connect(lambda _=False, tid=tab_id: self.remove_tab((self.__from_tabid_to_index(tid), tid)))
        self.tabBar().setTabButton(index, QTabBar.RightSide, close_button)
        self.tabMoved(0, 0)
        print(f"Info: add_tab -> Current tabs len: {len(self.tabs_id_dict)}")
        return index
    
    def tabMoved(self, from_index, to_index):
        """ 处理标签移动事件 """
        for tab_id, tab_info in self.tabs_id_dict.items():
            tab_info["index"] = self.indexOf(tab_info["BrowserTab"])

    def remove_tab(self, get_data:tuple):
        tab_index=get_data[0]
        tab_id=get_data[1]
        if self.count() > 1:
            if tab_id not in self.tabs_id_dict:
                print(f"警告: 未知的标签ID {tab_id}")
                return
            if tab_id and tab_id in self.tabs_id_dict:
                webviewTab = self.tabs_id_dict[tab_id]["BrowserTab"]
                target_index = self.indexOf(webviewTab)
                webviewTab.stop()
                self.removeTab(target_index)
                webviewTab.deleteLater()
                del self.tabs_id_dict[tab_id]
                print(f"Info: remove_tab -> Current tabs len: {len(self.tabs_id_dict)}")
            else:
                print(f"Warning: remove_tab -> Tab index is None.")
                self.removeTab(tab_index)
        else:
            dialog = BrowserQuitDialog(self)
            if dialog.exec_() == QDialog.Accepted:
                self.main_window.request_close("last_tab_closed")
            else:
                pass
        
class Browser_MainWindow(QMainWindow): # 浏览器主窗口

    def __init__(self, origin_url=None, standalone=False):
        super().__init__()
        self.setAttribute(qt_Core.Qt.WA_DeleteOnClose, True)
        self._allow_close = False
        self._standalone = standalone
        self.setWindowTitle("地图帮助浏览器")
        self.setGeometry(180, 80, 1160, 740)
        self.profile = self._create_browser_profile()

        # 注册自定义视频流协议
        VideoStreamHandler.register_scheme()
        
        # 创建视频流处理器并安装
        self.video_stream_handler = VideoStreamHandler(self)
        for protocol in VideoStreamHandler.SUPPORTED_PROTOCOLS:
            self.profile.installUrlSchemeHandler(
                protocol.encode(), 
                self.video_stream_handler
            )
            print(f"Info: Browser_MainWindow.__init__ -> Installed scheme handler: {protocol}")
        
        # 检查并启动媒体服务器
        if not check_media_server():
            print("Info: Browser_MainWindow.__init__ -> Starting media server...")
            start_media_server_if_needed()
        self.media_server_url = get_media_server_url()

        # 创建媒体流管理器
        self.media_stream_manager = MediaStreamManager(self.media_server_url)

        QWebEngineSettings.globalSettings().setAttribute(
            QWebEngineSettings.PlaybackRequiresUserGesture, False
        )
        QWebEngineSettings.globalSettings().setAttribute(
            QWebEngineSettings.WebRTCPublicInterfacesOnly, False
        )

        #----------------------------------------------------------------#
        # 工具栏和地址栏
        toolbar = QToolBar()
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(16, 16))
        self.addToolBar(toolbar)
        # 导航按钮
        back_btn_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack)
        forward_btn_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight)
        refresh_btn_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload)
        stop_btn_icon = QApplication.style().standardIcon(QStyle.StandardPixmap.SP_BrowserStop)
        go_btn_icon = self.create_adjust_icon(QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ToolBarVerticalExtensionButton), 270)
        self.back_btn = QPushButton()
        self.back_btn.setIcon(back_btn_icon)
        self.forward_btn = QPushButton()
        self.forward_btn.setIcon(forward_btn_icon)
        self.refresh_btn = QPushButton()
        self.refresh_btn.setIcon(refresh_btn_icon)
        self.go_btn = QPushButton()
        self.go_btn.setIcon(go_btn_icon)
        self.stop_btn = QPushButton()
        self.stop_btn.setIcon(stop_btn_icon)
        self.url_bar = QLineEdit()
        self.url_bar.setClearButtonEnabled(True)
        self.url_bar.setPlaceholderText("输入地图帮助页面地址或站点 URL")

        self._style_shell(toolbar)
        self._style_nav_button(self.back_btn, "后退")
        self._style_nav_button(self.forward_btn, "前进")
        self._style_nav_button(self.refresh_btn, "刷新")
        self._style_nav_button(self.stop_btn, "停止加载")
        self._style_nav_button(self.go_btn, "打开地址")

        toolbar.addWidget(self.back_btn)
        toolbar.addWidget(self.forward_btn)
        toolbar.addWidget(self.refresh_btn)
        toolbar.addWidget(self.stop_btn)
        toolbar.addWidget(self.url_bar)
        toolbar.addWidget(self.go_btn)

        # 标签
        self.tabs = BrowserTabWidget(self)
        self.setCentralWidget(self.tabs)
        # self.tabs.tabCloseRequested.connect(self.__close_tab)
        self.tabs.currentChanged.connect(self.__tab_changed)
        self.tabs.new_tab_btn.clicked.connect(self.create_new_tab_with_local)
        self.tabs.download_btn.clicked.connect(lambda x:self.toggle_download_manager("None"))

        # 初始化URL标签
        show_url = QUrl(origin_url) if origin_url else self.__get_local_page_url()
        self.add_new_tab(show_url)

        # 信号
        self.back_btn.clicked.connect(self.navigate_back)
        self.forward_btn.clicked.connect(self.navigate_forward)
        self.refresh_btn.clicked.connect(self.refresh_page)
        self.go_btn.clicked.connect(self.load_url)
        self.stop_btn.clicked.connect(self.stop_tab)
        self.url_bar.returnPressed.connect(self.load_url)
        self._register_shortcuts()
        
        #----------------------------------------------------------------#
        # 下载管理器
        self.show_download_dock = False
        self.download_manager = DownloadManager(self)
        self.my_download_queue = set()
        self.profile.downloadRequested.connect(self._handle_profile_download_requested)
        self.download_dock = DownloadManagerDockWidget("下载管理", self, self.download_manager)
        self.download_dock.visibility.connect(lambda x:self.toggle_download_manager(x))
        self.addDockWidget(qt_Core.Qt.RightDockWidgetArea, self.download_dock)

        self.download_dock.setVisible(self.show_download_dock)
        self._sync_download_button()
    
    def _handle_media_save(self, media_url: QUrl):
        """处理媒体另存为请求"""
        if not media_url.isEmpty():
            self.current_webview().page().download(media_url)

    #  基本共有方法
    def current_webview(self) -> WebView:
        return self.tabs.currentWidget().webview
    
    # def register_custom_url_scheme(self):
    #     """ 创建自定义 URL 方案 """
    #     myHandler = VideoStreamHandler(self)
    #     self.video_scheme = QWebEngineUrlScheme(b"videostream")
    #     self.video_scheme.setSyntax(QWebEngineUrlScheme.Syntax.HostAndPort)
    #     self.video_scheme.setDefaultPort(9999)
    #     # scheme.setFlags(QWebEngineUrlScheme.SecureScheme | QWebEngineUrlScheme.LocalScheme)
    #     QWebEngineUrlScheme.registerScheme(self.video_scheme) 
    #     print(f"Info: 已提交注册scheme -> {self.video_scheme}")
    #     return myHandler
    
    def add_new_tab(self, url:QUrl=None, insert_index=None) -> WebView:
        """ 添加新标签页 """
        new_tab = BrowserTab(self)
        index = self.tabs.add_tab(new_tab, "新标签页", insert_index=insert_index)
        self.tabs.setCurrentIndex(index)
        
        if url:
            if url.scheme() == "data":
                new_tab.webview.load(url)
            elif url.isLocalFile():
                new_tab.webview.load(self.__get_local_page_url(url))
            else:
                new_tab.webview.load(QUrl(url))
        return new_tab.webview
    def create_new_tab(self, outside_url=None) -> WebView:
        base_index = self.tabs.currentIndex()
        insert_index = base_index + 1 if base_index != -1 else None
        return self.add_new_tab(outside_url, insert_index=insert_index)
    
    def create_adjust_icon(self, icon_path, angle=0, width=18, height=18) -> QIcon:
        """ 创建调整过的图标 """
        if isinstance(icon_path, QIcon):
            icon_path = icon_path.pixmap(width, height)
        pixmap = QPixmap(icon_path)
        pixmap = pixmap.transformed(QTransform().rotate(angle))
        return QIcon(pixmap)

    def _style_shell(self, toolbar: QToolBar):
        self.setStyleSheet("""
            QMainWindow {
                background: #F4F6F9;
            }
            QToolBar {
                background: rgba(248, 250, 252, 0.96);
                border: none;
                border-bottom: 1px solid #E5EAF1;
                spacing: 5px;
                padding: 7px 10px;
            }
            QLineEdit {
                min-height: 32px;
                border: 1px solid #D9E2EC;
                border-radius: 16px;
                padding: 0 12px;
                background: white;
                color: #0F172A;
                selection-background-color: #BFDBFE;
                font-size: 12px;
            }
            QLineEdit:focus {
                border-color: #AFC0D5;
                background: #FDFEFF;
            }
        """)
        toolbar.setStyleSheet("QToolBar { padding-left: 10px; padding-right: 10px; }")

    def _style_nav_button(self, button: QPushButton, tooltip: str):
        button.setToolTip(tooltip)
        button.setCursor(qt_Core.Qt.PointingHandCursor)
        button.setFixedSize(30, 30)
        button.setStyleSheet("""
            QPushButton {
                border: 1px solid #E4EAF1;
                border-radius: 15px;
                background: white;
                color: #475569;
            }
            QPushButton:hover {
                background: #F8FAFC;
                border-color: #D5DEE9;
                color: #0F172A;
            }
            QPushButton:pressed {
                background: #EEF2F6;
            }
            QPushButton:disabled {
                background: #F8FAFC;
                border-color: #EDF2F7;
                color: #94A3B8;
            }
        """)

    def _sync_download_button(self):
        self.tabs.download_btn.setText("DL")

    def _register_shortcuts(self):
        new_tab_action = QAction(self)
        new_tab_action.setShortcut("Ctrl+T")
        new_tab_action.triggered.connect(self.create_new_tab_with_local)
        self.addAction(new_tab_action)

        close_tab_action = QAction(self)
        close_tab_action.setShortcut("Ctrl+W")
        close_tab_action.triggered.connect(self.close_current_tab)
        self.addAction(close_tab_action)

        focus_url_action = QAction(self)
        focus_url_action.setShortcut("Ctrl+L")
        focus_url_action.triggered.connect(self.focus_url_bar)
        self.addAction(focus_url_action)

        reload_action = QAction(self)
        reload_action.setShortcut("F5")
        reload_action.triggered.connect(self.refresh_page)
        self.addAction(reload_action)

        media_test_action = QAction(self)
        media_test_action.setShortcut("Ctrl+M")
        media_test_action.triggered.connect(self.open_media_test_page)
        self.addAction(media_test_action)

    def open_media_test_page(self):
        """打开媒体测试页面"""
        if check_media_server(self.media_server_url):
            media_url = QUrl(f"{self.media_server_url}/app/media_test.html")
        else:
            media_url = QUrl.fromLocalFile(str(MEDIA_TEST_PAGE_PATH.resolve()))
        base_index = self.tabs.currentIndex()
        insert_index = base_index + 1 if base_index != -1 else None
        self.add_new_tab(media_url, insert_index=insert_index)

    def _create_browser_profile(self) -> QWebEngineProfile:
        profile = QWebEngineProfile("map_help_browser", self)
        cache_path = browser_runtime_path("profile", "cache")
        storage_path = browser_runtime_path("profile", "storage")
        download_path = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))
        cache_path.mkdir(parents=True, exist_ok=True)
        storage_path.mkdir(parents=True, exist_ok=True)
        download_path.mkdir(parents=True, exist_ok=True)
        profile.setCachePath(str(cache_path))
        profile.setPersistentStoragePath(str(storage_path))
        profile.setDownloadPath(str(download_path))
        profile.setHttpCacheType(QWebEngineProfile.DiskHttpCache)
        profile.setPersistentCookiesPolicy(QWebEngineProfile.AllowPersistentCookies)
        return profile

    def request_close(self, reason: str = "unknown"):
        self._allow_close = True
        self.close()

    def _build_download_key(self, download:QWebEngineDownloadItem) -> str:
        return f"{download.url().toString()}_{download.suggestedFileName()}"

    def _handle_profile_download_requested(self, download:QWebEngineDownloadItem):
        download_key = self._build_download_key(download)
        if download_key in self.my_download_queue:
            download.cancel()
            return
        self.my_download_queue.add(download_key)
        self.on_download_requested(download)

    def _untrack_download(self, download:QWebEngineDownloadItem):
        self.my_download_queue.discard(self._build_download_key(download))
    
    # 基本私有方法
    def __get_local_page_url(self, custom_url:str|QUrl = None) -> QUrl:
        """生成本地欢迎页面 URL，优先通过媒体服务器 HTTP 访问。"""
        if custom_url is not None:
            if isinstance(custom_url, str):
                return QUrl.fromLocalFile(str(Path(custom_url).resolve()))
            if isinstance(custom_url, QUrl):
                return custom_url
            return QUrl()

        if check_media_server(self.media_server_url):
            return QUrl(f"{self.media_server_url}/app/media_test.html")
        return QUrl.fromLocalFile(str(WELCOME_PAGE_PATH.resolve()))
    def __update_title(self, title:str, index):
        """ 更新Tab标题 """
        display_title = title.strip() if title else "Unknown Title"
        if len(display_title) > 15:
            display_title = display_title[:15] + "..."
        self.tabs.setTabText(index, display_title)
        print(f"Info: __update_title -> 已更新标题：{display_title} (原始标题: {title})")
    def __update_navigation_buttons(self, webview:WebView):
        """ 更新导航按钮 """
        self.back_btn.setEnabled(webview.history().canGoBack())
        self.forward_btn.setEnabled(webview.history().canGoForward())

    # def __download_widevine(self):
    #     cdm_url = "https://dl.google.com/widevine-cdm/1.4.8.903-linux-x64.zip"

    @pyqtSlot(int)
    def __tab_changed(self, index):
        if index == -1:
            return
        current_tab = self.tabs.widget(index)
        if not current_tab:
            return

        webview = self.tabs.widget(index).webview
        self.url_bar.setText(webview.url().toString())
        self.__update_title(webview.title(), index)
        self.__update_navigation_buttons(webview)

    # 按键处理函数
    @pyqtSlot()
    def create_new_tab_with_local(self):
        """创建带本地页面的新标签页"""
        base_index = self.tabs.currentIndex()
        insert_index = base_index + 1 if base_index != -1 else None
        self.add_new_tab(self.__get_local_page_url(), insert_index=insert_index)
    @pyqtSlot()
    def focus_url_bar(self):
        self.url_bar.setFocus()
        self.url_bar.selectAll()
    @pyqtSlot()
    def close_current_tab(self):
        current_index = self.tabs.currentIndex()
        if current_index == -1:
            return
        current_tab = self.tabs.widget(current_index)
        if current_tab is None:
            return
        self.tabs.remove_tab((current_index, current_tab.uuid))
    @pyqtSlot()
    def load_url(self):
        url = self.url_bar.text()
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        self.current_webview().load(QUrl(url))
    @pyqtSlot()
    def navigate_back(self):
        self.current_webview().back()
    @pyqtSlot()
    def navigate_forward(self):
        self.current_webview().forward()
    @pyqtSlot()
    def refresh_page(self):
        self.current_webview().reload()
        self.__update_title(self.current_webview().title(), self.tabs.currentIndex())
    @pyqtSlot()
    def stop_tab(self):
        self.current_webview().stop()
    
    # 下载控制
    def on_download_requested(self, download:QWebEngineDownloadItem):
        """ 启动下载确认对话框 """
        dialog = DownloadStartDialog(download, default_path=self.download_manager.download_dir)
        if dialog.exec_() == QDialog.Accepted:
            self.download_manager.setPath(dialog.line_edit.text())
            self.download_manager.add_download(download)
        else:
            self._untrack_download(download)
            download.cancel()
    def toggle_download_manager(self, visibility="None"):
        """切换下载管理器可见性"""
        if visibility != "None":
            self.show_download_dock = visibility
        else:
            self.show_download_dock = not self.download_dock.isVisible()
        self.download_dock.setVisible(self.show_download_dock)
        self._sync_download_button()
    
    # 其它配置
    def keyPressEvent(self, event):
        """按键事件"""
        if event.key() == qt_Core.Qt.Key_Escape and self.isFullScreen():
            self.showNormal()
            event.accept()
        else:
            super().keyPressEvent(event)
    
    def _cleanup_webviews(self):
        """释放 QWebEngine 页面，避免关闭窗口后进程残留。"""
        if hasattr(self, "download_dock"):
            self.download_dock.setVisible(False)
        if hasattr(self, "_dev_tools_dock") and self._dev_tools_dock is not None:
            self._dev_tools_dock.setVisible(False)

        for index in range(self.tabs.count() - 1, -1, -1):
            tab = self.tabs.widget(index)
            if tab is None:
                continue
            if hasattr(tab, "stop"):
                tab.stop()
            elif hasattr(tab, "webview"):
                tab.webview.stop()
                page = tab.webview.page()
                tab.webview.setPage(None)
                if page is not None:
                    page.deleteLater()
                tab.webview.deleteLater()
        QCoreApplication.processEvents()

    def _quit_application(self):
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event):
        """ 窗口关闭事件 - 确保 QWebEngine 资源正确清理 """
        spontaneous = event.spontaneous()
        if not self._allow_close:
            if spontaneous:
                dialog = BrowserQuitDialog(self)
                if dialog.exec_() != QDialog.Accepted:
                    event.ignore()
                    return
                self._allow_close = True
            else:
                _debug_log("Browser_MainWindow.closeEvent -> blocked unexpected programmatic close")
                event.ignore()
                return

        self._cleanup_webviews()

        if hasattr(self, 'media_stream_manager'):
            self.media_stream_manager.cleanup_all_streams()

        event.accept()
        super().closeEvent(event)

        if self._standalone:
            QTimer.singleShot(0, self._quit_application)
    
    def close(self):
        return super().close()
    
    def play_video_stream(self, video_url, video_format='mp4', width=None, height=None, fps=None):
        """
        在浏览器中播放视频流
        
        Args:
            video_url: 视频 URL
            video_format: 视频格式 (mp4, webm, hls, dash 等)
            width: 视频宽度（可选）
            height: 视频高度（可选）
            fps: 帧率（可选）
        """
        try:
            # 创建视频流
            stream_url, stream_id = self.media_stream_manager.create_stream(
                video_url, 
                video_format,
                width,
                height,
                fps
            )
            
            if stream_url:
                # 在新标签页中打开视频流
                video_page_url = QUrl(f"stream://{video_url}?format={video_format}")
                self.create_new_tab(video_page_url)
                print(f"Info: play_video_stream -> 视频流已创建：{stream_id}")
                return stream_id
            else:
                print(f"Warning: play_video_stream -> 无法创建视频流")
                return None
        except Exception as e:
            print(f"Error: play_video_stream -> {str(e)}")
            return None
    
    def get_video_info(self, video_url):
        """
        获取视频信息
        
        Args:
            video_url: 视频 URL
            
        Returns:
            dict: 视频信息（宽度、高度、帧率、时长等）
        """
        try:
            return self.media_stream_manager.get_video_info(video_url)
        except Exception as e:
            print(f"Error: get_video_info -> {str(e)}")
            return None

# 启动浏览器
def start_browser():
    app = ensure_application(standalone=True)
    browser = Browser_MainWindow(standalone=True)
    browser.destroyed.connect(lambda *_: QTimer.singleShot(0, lambda: app.quit() if QApplication.instance() else None))
    browser.show()
    sys.exit(app.exec_())

if __name__ == "__main__": # Test
    import PyQt5
    print("PyQt5 版本:", PyQt5.QtCore.PYQT_VERSION_STR)
    start_browser()
