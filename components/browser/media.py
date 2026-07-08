"""浏览器媒体层：QWebEngine 自定义协议、媒体服务器生命周期与流管理。

本模块负责三件事：
1. 在 Qt WebEngine 中注册自定义 URL Scheme（如 stream://、hls://），将播放请求转发给本地 Flask 媒体服务器；
2. 探测/启动/校验媒体服务器（components/browser/server.py），并选择可用端口；
3. 维护浏览器侧的活动流列表，提供健康检查与视频元信息查询。

端口选择说明：
- 默认优先 18080，避开 Windows Hyper-V 保留段（如 8763–8862）及常见开发端口冲突；
- 可通过环境变量 BROWSER_MEDIA_PORT 强制指定端口。
"""

import os
import sys
import json
import time
import socket
import tempfile
import threading
import subprocess
from urllib.parse import urlparse, parse_qs

from PyQt5.QtCore import QObject, pyqtSignal, QByteArray, QBuffer, QIODevice, Qt
from PyQt5.QtWebEngineCore import QWebEngineUrlSchemeHandler, QWebEngineUrlRequestJob

# ---------------------------------------------------------------------------
# 媒体服务器协议版本与身份标识（须与 server.py 保持一致）
# ---------------------------------------------------------------------------
MEDIA_SERVER_API_VERSION = 5
MEDIA_SERVER_SIGNATURE = "browser-media-server-20250708"

# 候选端口：按优先级排列；18080/58080 通常不在系统保留范围内
DEFAULT_MEDIA_PORTS = (18080, 58080, 8000, 8080)

# 当前会话实际使用的端口；resolve/start 成功后写入
_active_media_port = None

# find_ffmpeg() 的模块级缓存，避免重复探测
FFMPEG_PATH = None


def can_bind_port(port):
    """检测本机 127.0.0.1 上指定端口是否可绑定（未被占用且非系统保留）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def get_media_server_port():
    """返回媒体服务器端口：优先已激活端口，其次环境变量，最后默认值。"""
    global _active_media_port
    if _active_media_port:
        return _active_media_port
    env_port = os.environ.get("BROWSER_MEDIA_PORT", "").strip()
    if env_port.isdigit():
        return int(env_port)
    return DEFAULT_MEDIA_PORTS[0]


def get_media_server_url(port=None):
    """构造媒体服务器根 URL，统一使用 127.0.0.1 以避免 localhost 解析差异。"""
    return f"http://127.0.0.1:{port or get_media_server_port()}"


def is_port_listening(port):
    """检测指定端口是否已有 TCP 服务在监听。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def resolve_media_server_port():
    """选择可用端口：优先复用已运行的本服务，否则找第一个可绑定的候选端口。

    跳过已被其他 HTTP 服务占用且 /health 签名不匹配的端口，避免误连 CGDA 等第三方服务。
    """
    global _active_media_port
    candidates = []
    for port in (get_media_server_port(), *DEFAULT_MEDIA_PORTS):
        if port not in candidates:
            candidates.append(port)

    for port in candidates:
        media_server_url = get_media_server_url(port)
        if check_media_server(media_server_url):
            _active_media_port = port
            return port

        status = get_media_server_status(media_server_url)
        if status and status.get("server_signature") == MEDIA_SERVER_SIGNATURE:
            _active_media_port = port
            return port
        # 端口被占用且 /health 返回 ok，但签名不符 → 视为外部服务，跳过
        if status and status.get("status") == "ok":
            continue
        if not is_port_listening(port) and can_bind_port(port):
            _active_media_port = port
            return port

    _active_media_port = candidates[0]
    return candidates[0]


class VideoStreamHandler(QWebEngineUrlSchemeHandler):
    """QWebEngine 自定义 Scheme 处理器，将 scheme:// 请求代理到本地媒体服务器。

    典型 URL 形如 ``stream://example.com/video.mp4?format=webm``，
    处理器会将其转为 ``GET /stream/webm?url=...`` 并从 Flask 服务器拉取转码后的字节流，
    再通过 QWebEngineUrlRequestJob 写回浏览器。
    """

    SUPPORTED_PROTOCOLS = ['custom-video', 'stream', 'rtmp', 'rtsp', 'hls', 'dash']

    MIME_TYPES = {
        'mp4': 'video/mp4',
        'webm': 'video/webm',
        'ogg': 'video/ogg',
        'avi': 'video/x-msvideo',
        'mov': 'video/quicktime',
        'wmv': 'video/x-ms-wmv',
        'flv': 'video/x-flv',
        'm3u8': 'application/x-mpegURL',
        'mpd': 'application/dash+xml',
        'ts': 'video/MP2T',
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.media_server_url = get_media_server_url()

    def requestStarted(self, request):
        """Qt 回调：解析自定义 scheme URL 并启动后台线程向媒体服务器拉流。"""
        url = request.requestUrl().toString()

        try:
            parsed_url = urlparse(url)
            protocol = parsed_url.scheme

            if protocol not in self.SUPPORTED_PROTOCOLS:
                request.fail(QWebEngineUrlRequestJob.RequestDenied)
                return

            # scheme 的 authority + path 即为原始视频地址（query 单独解析 format）
            video_url = parsed_url.netloc + parsed_url.path
            query_params = parse_qs(parsed_url.query)
            video_format = query_params.get('format', ['mp4'])[0]

            self._process_video_stream(request, video_url, video_format)

        except Exception as e:
            request.fail(QWebEngineUrlRequestJob.RequestFailed)
            print(f"Error: VideoStreamHandler.requestStarted -> {str(e)}")

    def _process_video_stream(self, request, video_url, video_format):
        """连接媒体服务器 /stream 端点，在守护线程中分块写入 QWebEngineUrlRequestJob。"""
        try:
            stream_url = f"{self.media_server_url}/stream/{video_format}?url={video_url}"
            import urllib.request

            req = urllib.request.Request(
                stream_url,
                headers={
                    'Accept': f'video/{video_format}',
                    'Cache-Control': 'no-cache'
                }
            )

            response = urllib.request.urlopen(req, timeout=10)
            mime_type = response.headers.get('Content-Type', self.MIME_TYPES.get(video_format, 'video/mp4'))
            request.setMimeType(mime_type)

            buffer = QBuffer()
            buffer.open(QIODevice.ReadWrite)

            def stream_data():
                try:
                    chunk_size = 64 * 1024
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        buffer.seek(0)
                        buffer.resize(0)
                        buffer.write(chunk)
                        buffer.seek(0)
                        request.write(buffer.readAll())

                        # 客户端已断开时停止写入
                        if not request.isSignalConnected(Qt.SIGNAL('write(QByteArray*)')):
                            break
                except Exception as e:
                    print(f"Error: stream_data -> {str(e)}")
                finally:
                    buffer.close()

            stream_thread = threading.Thread(target=stream_data, daemon=True)
            stream_thread.start()

            print(f"Info: VideoStreamHandler -> Streaming: {video_url} as {video_format}")

        except Exception as e:
            request.fail(QWebEngineUrlRequestJob.RequestFailed)
            print(f"Error: _process_video_stream -> {str(e)}")

    @staticmethod
    def register_scheme():
        """在 QApplication 创建前注册所有自定义 scheme（须在首个 QWebEngineView 之前调用）。"""
        from PyQt5.QtWebEngineCore import QWebEngineUrlScheme

        for protocol in VideoStreamHandler.SUPPORTED_PROTOCOLS:
            scheme_name = protocol.encode()

            try:
                scheme = QWebEngineUrlScheme(scheme_name)
                scheme.setFlags(
                    QWebEngineUrlScheme.SecureScheme |
                    QWebEngineUrlScheme.CorsEnabled |
                    QWebEngineUrlScheme.LocalScheme |
                    QWebEngineUrlScheme.LocalAccessAllowed
                )
                scheme.setDefaultPort(0)
                QWebEngineUrlScheme.registerScheme(scheme)
                print(f"Info: VideoStreamHandler -> Registered scheme: {protocol}")
            except Exception as e:
                print(f"Info: VideoStreamHandler -> Scheme {protocol} already registered or error: {str(e)}")


class MediaStreamManager(QObject):
    """浏览器侧媒体流会话管理器，维护 stream_id → 元数据的映射。

    实际转码由 server.py 完成；本类负责生成 stream URL、健康检查及关闭时清理。
    """

    stream_created = pyqtSignal(str)
    stream_removed = pyqtSignal(str)

    def __init__(self, media_server_url=None):
        super().__init__()
        self.media_server_url = media_server_url or get_media_server_url()
        self.streams = {}
        self._lock = threading.Lock()

    def create_stream(self, video_url, video_format='mp4', width=None, height=None, fps=None):
        """登记一条转码流并返回 (stream_url, stream_id)；失败返回 (None, None)。"""
        try:
            params = {'url': video_url}
            if width:
                params['width'] = str(width)
            if height:
                params['height'] = str(height)
            if fps:
                params['fps'] = str(fps)

            query = '&'.join([f"{k}={v}" for k, v in params.items()])
            stream_url = f"{self.media_server_url}/stream/{video_format}?{query}"
            stream_id = f"stream_{hash(video_url)}_{int(time.time())}"

            health = self.health_check()
            if health.get('status') != 'ok':
                raise Exception(f"Media server is unavailable: {health}")

            with self._lock:
                self.streams[stream_id] = {
                    'url': video_url,
                    'format': video_format,
                    'stream_url': stream_url,
                    'created_at': time.time(),
                    'active': True
                }

            self.stream_created.emit(stream_id)
            return stream_url, stream_id

        except Exception as e:
            print(f"Error: MediaStreamManager.create_stream -> {str(e)}")
            return None, None

    def get_stream_info(self, stream_id):
        """返回指定 stream_id 的本地缓存信息，不存在则 None。"""
        return self.streams.get(stream_id)

    def remove_stream(self, stream_id):
        """停止服务器端流并移除本地记录；成功返回 True。"""
        with self._lock:
            if stream_id in self.streams:
                self._stop_stream_on_server(stream_id)
                del self.streams[stream_id]
                self.stream_removed.emit(stream_id)
                return True
        return False

    def _stop_stream_on_server(self, stream_id):
        """调用媒体服务器 POST /api/stop 终止 FFmpeg 子进程。"""
        import urllib.request
        try:
            stop_url = f"{self.media_server_url}/api/stop"
            data = json.dumps({'stream_id': stream_id}).encode('utf-8')
            req = urllib.request.Request(stop_url, data=data, headers={'Content-Type': 'application/json'}, method='POST')
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            print(f"Warning: _stop_stream_on_server -> {str(e)}")

    def get_video_info(self, video_url):
        """通过 /api/info 获取远程视频的宽高、时长等元信息（依赖 ffprobe）。"""
        import urllib.request
        try:
            info_url = f"{self.media_server_url}/api/info?url={video_url}"
            req = urllib.request.Request(info_url)
            response = urllib.request.urlopen(req, timeout=10)
            if response.status == 200:
                return json.loads(response.read().decode('utf-8'))
            return None
        except Exception as e:
            print(f"Error: MediaStreamManager.get_video_info -> {str(e)}")
            return None

    def cleanup_all_streams(self):
        """窗口关闭时调用，停止并清除所有已登记的流。"""
        stream_ids = list(self.streams.keys())
        for stream_id in stream_ids:
            self.remove_stream(stream_id)
        print(f"Info: MediaStreamManager -> Cleaned up {len(stream_ids)} streams")

    def health_check(self):
        """请求 /health，返回 JSON 字典；不可达时返回含 status=error 的字典。"""
        import urllib.request
        try:
            health_url = f"{self.media_server_url}/health"
            req = urllib.request.Request(health_url)
            response = urllib.request.urlopen(req, timeout=5)
            if response.status == 200:
                return json.loads(response.read().decode('utf-8'))
            return {'status': 'error', 'code': response.status}
        except Exception as e:
            return {'status': 'error', 'message': str(e)}


class VideoInfo:
    """视频 URL 解析与格式推断的纯工具类（无网络 I/O）。"""

    @staticmethod
    def parse_url(video_url):
        """识别常见视频站点并提取 video_id、域名等结构化字段。"""
        parsed = urlparse(video_url)
        video_domains = {
            'youtube.com': 'youtube',
            'youtu.be': 'youtube',
            'vimeo.com': 'vimeo',
            'bilibili.com': 'bilibili',
            'youku.com': 'youku',
            'tudou.com': 'tudou',
            'iqiyi.com': 'iqiyi',
            'qq.com': 'qq',
            'mgtv.com': 'mgtv',
        }

        source = 'unknown'
        for domain, name in video_domains.items():
            if domain in parsed.netloc:
                source = name
                break

        video_id = None
        if source == 'youtube':
            if 'watch' in parsed.path:
                query = parse_qs(parsed.query)
                video_id = query.get('v', [None])[0]
            elif parsed.path.startswith('/embed/'):
                video_id = parsed.path.split('/')[2]
        elif source == 'vimeo':
            video_id = parsed.path.strip('/')
        elif source == 'bilibili':
            if '/video/' in parsed.path:
                video_id = parsed.path.split('/video/')[-1].split('/')[0]

        return {
            'url': video_url,
            'source': source,
            'video_id': video_id,
            'domain': parsed.netloc,
            'path': parsed.path,
            'query': parsed.query
        }

    @staticmethod
    def guess_format(video_url):
        """根据 URL 路径后缀推断容器/协议类型，默认 mp4。"""
        parsed = urlparse(video_url)
        path = parsed.path.lower()
        format_map = {
            '.mp4': 'mp4',
            '.webm': 'webm',
            '.ogg': 'ogg',
            '.ogv': 'ogg',
            '.avi': 'avi',
            '.mov': 'mov',
            '.wmv': 'wmv',
            '.flv': 'flv',
            '.m3u8': 'hls',
            '.mpd': 'dash',
            '.ts': 'ts',
        }
        for ext, fmt in format_map.items():
            if path.endswith(ext):
                return fmt
        return 'mp4'


def find_ffmpeg():
    """查找 FFmpeg 可执行文件：优先 PATH 中的较新版本，其次组件内置路径。"""
    global FFMPEG_PATH
    if FFMPEG_PATH:
        return FFMPEG_PATH

    import shutil

    system_ffmpeg = shutil.which('ffmpeg')
    if system_ffmpeg:
        try:
            result = subprocess.run([system_ffmpeg, '-version'], capture_output=True, text=True, timeout=5)
            version_line = result.stdout.split('\n')[0] if result.stdout else ''
            if any(v in version_line for v in ['version N-', 'version 4.', 'version 5.', 'version 6.', 'version 7.']):
                FFMPEG_PATH = system_ffmpeg
                print(f"Info: find_ffmpeg -> System FFmpeg: {FFMPEG_PATH}")
                return FFMPEG_PATH
        except Exception:
            pass

    try:
        from project_paths import browser_runtime_path
        ext_ffmpeg = browser_runtime_path('ffmpeg', 'ffmpeg.exe' if sys.platform == 'win32' else 'ffmpeg')
        if os.path.exists(ext_ffmpeg):
            FFMPEG_PATH = str(ext_ffmpeg)
            print(f"Info: find_ffmpeg -> Bundled FFmpeg: {FFMPEG_PATH}")
            return FFMPEG_PATH
    except Exception:
        pass

    print("Warning: find_ffmpeg -> FFmpeg not found.")
    return None


def get_media_server_status(media_server_url=None):
    """GET /health 并返回 JSON；连接失败或非 200 时返回 None（不抛异常）。"""
    media_server_url = media_server_url or get_media_server_url()
    import urllib.request
    try:
        health_url = f"{media_server_url}/health"
        req = urllib.request.Request(health_url)
        response = urllib.request.urlopen(req, timeout=3)
        if response.status == 200:
            return json.loads(response.read().decode('utf-8'))
        return None
    except Exception:
        return None


def check_media_server(media_server_url=None):
    """校验媒体服务器是否为本项目实例且 API 版本满足要求。"""
    media_server_url = media_server_url or get_media_server_url()
    data = get_media_server_status(media_server_url)
    if not data:
        return False
    return (
        data.get('status') == 'ok' and
        data.get('api_version', 0) >= MEDIA_SERVER_API_VERSION and
        data.get('server_signature') == MEDIA_SERVER_SIGNATURE
    )


def stop_media_server_on_port(port):
    """Windows 专用：终止监听指定端口的进程（仅用于清理旧版本媒体服务器）。"""
    if sys.platform != 'win32':
        return False

    try:
        result = subprocess.run(['netstat', '-ano', '-p', 'tcp'], capture_output=True, text=True, timeout=5)
    except Exception as e:
        print(f"Warning: stop_media_server_on_port -> {str(e)}")
        return False

    pids = set()
    for line in result.stdout.splitlines():
        normalized = ' '.join(line.split())
        if f":{port} " not in normalized or 'LISTENING' not in normalized:
            continue
        parts = normalized.split(' ')
        if parts:
            pid = parts[-1]
            if pid.isdigit():
                pids.add(pid)

    stopped = False
    for pid in pids:
        try:
            subprocess.run(['taskkill', '/PID', pid, '/F'], capture_output=True, text=True, timeout=5)
            print(f"Info: stop_media_server_on_port -> Stopped process {pid} on port {port}")
            stopped = True
        except Exception as e:
            print(f"Warning: stop_media_server_on_port -> Failed to stop PID {pid}: {str(e)}")

    return stopped


def start_media_server_if_needed(port=None):
    """若媒体服务器未运行则后台启动 server.py，最多等待 15 秒。

    启动策略：
    - 目标端口已有合法实例 → 直接复用；
    - 同端口有旧签名实例 → 先 stop 再重启；
    - 目标端口被外部服务占用 → 在 DEFAULT_MEDIA_PORTS 中换端口；
    - 子进程日志写入 %TEMP%/browser_media_server_{port}.log。
    """
    global _active_media_port
    if port is None:
        port = resolve_media_server_port()
    else:
        _active_media_port = port

    media_server_url = get_media_server_url(port)
    if check_media_server(media_server_url):
        print(f"Info: start_media_server_if_needed -> Media server already running on port {port}")
        return True

    status = get_media_server_status(media_server_url)
    if status and status.get("server_signature") == MEDIA_SERVER_SIGNATURE:
        print(f"Info: start_media_server_if_needed -> Restarting stale media server on port {port}: {status}")
        stop_media_server_on_port(port)
        time.sleep(1)
    elif status and status.get("status") == "ok":
        for alt_port in DEFAULT_MEDIA_PORTS:
            if alt_port == port:
                continue
            alt_url = get_media_server_url(alt_port)
            if check_media_server(alt_url):
                _active_media_port = alt_port
                print(f"Info: start_media_server_if_needed -> Using existing media server on port {alt_port}")
                return True
            if not is_port_listening(alt_port) and can_bind_port(alt_port):
                port = alt_port
                _active_media_port = alt_port
                media_server_url = alt_url
                break
        else:
            print(f"Warning: start_media_server_if_needed -> No free media port among {DEFAULT_MEDIA_PORTS}")
            return False

    try:
        server_script = os.path.join(os.path.dirname(__file__), 'server.py')
        if not os.path.exists(server_script):
            print(f"Error: start_media_server_if_needed -> Server script not found: {server_script}")
            return False

        log_path = os.path.join(tempfile.gettempdir(), f"browser_media_server_{port}.log")
        log_file = open(log_path, "a", encoding="utf-8")
        creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
        env = os.environ.copy()
        env["PORT"] = str(port)
        env["BROWSER_MEDIA_PORT"] = str(port)

        subprocess.Popen(
            [sys.executable, server_script],
            cwd=os.path.dirname(server_script),
            stdout=log_file,
            stderr=log_file,
            creationflags=creationflags,
            env=env,
        )

        print(f"Info: start_media_server_if_needed -> Starting media server on port {port}...")
        for attempt in range(15):
            time.sleep(1)
            if check_media_server(media_server_url):
                _active_media_port = port
                print(f"Info: start_media_server_if_needed -> Media server started successfully on port {port}")
                return True
            if attempt == 14:
                print(f"Warning: start_media_server_if_needed -> Media server failed to start, see {log_path}")

        return False
    except Exception as e:
        print(f"Error: start_media_server_if_needed -> {str(e)}")
        return False


if __name__ == "__main__":
    print("Testing VideoStreamHandler...")
    test_url = "http://vjs.zencdn.net/v/oceans.mp4"
    info = VideoInfo.parse_url(test_url)
    print(f"Parsed URL: {info}")
    fmt = VideoInfo.guess_format(test_url)
    print(f"Guessed format: {fmt}")
    is_running = check_media_server()
    print(f"Media server running: {is_running}")
