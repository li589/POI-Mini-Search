import os
import sys
import json
import time
import socket
import threading
import subprocess
from urllib.parse import urlparse, parse_qs
from PyQt5.QtCore import QObject, pyqtSignal, QUrl, QByteArray, QBuffer, QIODevice, Qt
from PyQt5.QtWebEngineCore import QWebEngineUrlSchemeHandler, QWebEngineUrlRequestJob

MEDIA_SERVER_API_VERSION = 4
MEDIA_SERVER_SIGNATURE = "browser-media-server-20250416"

class VideoStreamHandler(QWebEngineUrlSchemeHandler):
    """
    自定义视频流 URL 协议处理器
    支持各种视频格式和流媒体协议的代理和转码
    """
    
    # 支持的协议前缀
    SUPPORTED_PROTOCOLS = ['custom-video', 'stream', 'rtmp', 'rtsp', 'hls', 'dash']
    
    # MIME 类型映射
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
        self.media_server_url = "http://localhost:8000"  # 媒体服务器地址
        
    def requestStarted(self, request):
        """处理 URL 请求"""
        url = request.requestUrl().toString()
        
        try:
            # 解析自定义 URL
            parsed_url = urlparse(url)
            protocol = parsed_url.scheme
            
            if protocol not in self.SUPPORTED_PROTOCOLS:
                request.fail(QWebEngineUrlRequestJob.RequestDenied)
                return
            
            # 提取视频真实 URL
            video_url = parsed_url.netloc + parsed_url.path
            query_params = parse_qs(parsed_url.query)
            
            # 获取视频格式
            video_format = query_params.get('format', ['mp4'])[0]
            
            # 处理视频流
            self._process_video_stream(request, video_url, video_format)
            
        except Exception as e:
            request.fail(QWebEngineUrlRequestJob.RequestFailed)
            print(f"Error: VideoStreamHandler.requestStarted -> {str(e)}")
    
    def _process_video_stream(self, request, video_url, video_format):
        """处理视频流请求"""
        try:
            # 构造媒体服务器的流 URL
            stream_url = f"{self.media_server_url}/stream/{video_format}?url={video_url}"
            
            # 创建 HTTP 请求获取视频流
            import urllib.request
            
            req = urllib.request.Request(
                stream_url,
                headers={
                    'Accept': f'video/{video_format}',
                    'Cache-Control': 'no-cache'
                }
            )
            
            response = urllib.request.urlopen(req, timeout=10)
            
            # 获取 MIME 类型
            mime_type = response.headers.get('Content-Type', self.MIME_TYPES.get(video_format, 'video/mp4'))
            
            # 设置响应头
            request.setMimeType(mime_type)
            
            # 创建缓冲区
            buffer = QBuffer()
            buffer.open(QIODevice.ReadWrite)
            
            # 流式传输数据
            def stream_data():
                try:
                    chunk_size = 64 * 1024  # 64KB
                    while True:
                        chunk = response.read(chunk_size)
                        if not chunk:
                            break
                        buffer.seek(0)
                        buffer.resize(0)
                        buffer.write(chunk)
                        buffer.seek(0)
                        request.write(buffer.readAll())
                        
                        # 检查请求是否还被需要
                        if not request.isSignalConnected(Qt.SIGNAL('write(QByteArray*)')):
                            break
                except Exception as e:
                    print(f"Error: stream_data -> {str(e)}")
                finally:
                    buffer.close()
            
            # 在新线程中流式传输
            stream_thread = threading.Thread(target=stream_data, daemon=True)
            stream_thread.start()
            
            print(f"Info: VideoStreamHandler -> Streaming: {video_url} as {video_format}")
            
        except Exception as e:
            request.fail(QWebEngineUrlRequestJob.RequestFailed)
            print(f"Error: _process_video_stream -> {str(e)}")
    
    @staticmethod
    def register_scheme():
        """注册自定义 URL 协议"""
        from PyQt5.QtWebEngineCore import QWebEngineUrlScheme
        
        for protocol in VideoStreamHandler.SUPPORTED_PROTOCOLS:
            scheme_name = protocol.encode()
            
            try:
                # 创建 URL 协议
                scheme = QWebEngineUrlScheme(scheme_name)
                scheme.setFlags(
                    QWebEngineUrlScheme.SecureScheme |
                    QWebEngineUrlScheme.CorsEnabled |
                    QWebEngineUrlScheme.LocalScheme |
                    QWebEngineUrlScheme.LocalAccessAllowed
                )
                scheme.setDefaultPort(0)
                
                # 注册协议（如果已注册会抛出异常）
                QWebEngineUrlScheme.registerScheme(scheme)
                print(f"Info: VideoStreamHandler -> Registered scheme: {protocol}")
            except Exception as e:
                # 如果已注册，忽略错误
                print(f"Info: VideoStreamHandler -> Scheme {protocol} already registered or error: {str(e)}")


class MediaStreamManager(QObject):
    """
    媒体流管理器
    管理多个视频流的播放和清理
    """
    
    stream_created = pyqtSignal(str)  # 流创建
    stream_removed = pyqtSignal(str)  # 流移除
    
    def __init__(self, media_server_url="http://localhost:8000"):
        super().__init__()
        self.media_server_url = media_server_url
        self.streams = {}  # stream_id -> stream_info
        self._lock = threading.Lock()
        
    def create_stream(self, video_url, video_format='mp4', width=None, height=None, fps=None):
        """创建视频流"""
        try:
            # 构造流 URL
            params = {'url': video_url}
            if width:
                params['width'] = str(width)
            if height:
                params['height'] = str(height)
            if fps:
                params['fps'] = str(fps)
            
            query = '&'.join([f"{k}={v}" for k, v in params.items()])
            stream_url = f"{self.media_server_url}/stream/{video_format}?{query}"
            
            # 生成流 ID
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
        """获取流信息"""
        return self.streams.get(stream_id)
    
    def remove_stream(self, stream_id):
        """移除流"""
        with self._lock:
            if stream_id in self.streams:
                # 通知服务器停止流
                self._stop_stream_on_server(stream_id)
                del self.streams[stream_id]
                self.stream_removed.emit(stream_id)
                return True
        return False
    
    def _stop_stream_on_server(self, stream_id):
        """通知服务器停止流"""
        import urllib.request
        
        try:
            stop_url = f"{self.media_server_url}/api/stop"
            data = json.dumps({'stream_id': stream_id}).encode('utf-8')
            
            req = urllib.request.Request(
                stop_url,
                data=data,
                headers={'Content-Type': 'application/json'},
                method='POST'
            )
            
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            print(f"Warning: _stop_stream_on_server -> {str(e)}")
    
    def get_video_info(self, video_url):
        """获取视频信息"""
        import urllib.request
        
        try:
            info_url = f"{self.media_server_url}/api/info?url={video_url}"
            req = urllib.request.Request(info_url)
            response = urllib.request.urlopen(req, timeout=10)
            
            if response.status == 200:
                return json.loads(response.read().decode('utf-8'))
            else:
                return None
        except Exception as e:
            print(f"Error: MediaStreamManager.get_video_info -> {str(e)}")
            return None
    
    def cleanup_all_streams(self):
        """清理所有流"""
        stream_ids = list(self.streams.keys())
        for stream_id in stream_ids:
            self.remove_stream(stream_id)
        print(f"Info: MediaStreamManager -> Cleaned up {len(stream_ids)} streams")
    
    def health_check(self):
        """检查媒体服务器健康状态"""
        import urllib.request
        
        try:
            health_url = f"{self.media_server_url}/health"
            req = urllib.request.Request(health_url)
            response = urllib.request.urlopen(req, timeout=5)
            
            if response.status == 200:
                return json.loads(response.read().decode('utf-8'))
            else:
                return {'status': 'error', 'code': response.status}
        except Exception as e:
            return {'status': 'error', 'message': str(e)}


class VideoInfo:
    """视频信息工具类"""
    
    @staticmethod
    def parse_url(video_url):
        """解析视频 URL，提取信息"""
        parsed = urlparse(video_url)
        
        # 常见的视频网站域名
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
        
        # 检测视频来源
        source = 'unknown'
        for domain, name in video_domains.items():
            if domain in parsed.netloc:
                source = name
                break
        
        # 提取视频 ID（根据不同平台）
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
        """根据 URL 猜测视频格式"""
        parsed = urlparse(video_url)
        path = parsed.path.lower()
        
        # 常见视频格式扩展名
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
        
        # 默认返回 mp4
        return 'mp4'


def get_media_server_status(media_server_url="http://localhost:8000"):
    """获取媒体服务器健康状态。"""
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


def check_media_server(media_server_url="http://localhost:8000"):
    """检查媒体服务器是否运行且版本可用。"""
    data = get_media_server_status(media_server_url)
    if not data:
        return False
    return (
        data.get('status') == 'ok' and
        data.get('api_version', 0) >= MEDIA_SERVER_API_VERSION and
        data.get('server_signature') == MEDIA_SERVER_SIGNATURE
    )


def stop_media_server_on_port(port):
    """终止监听指定端口的旧媒体服务器进程。"""
    if sys.platform != 'win32':
        return False

    try:
        result = subprocess.run(
            ['netstat', '-ano', '-p', 'tcp'],
            capture_output=True,
            text=True,
            timeout=5
        )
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
            subprocess.run(
                ['taskkill', '/PID', pid, '/F'],
                capture_output=True,
                text=True,
                timeout=5
            )
            print(f"Info: stop_media_server_on_port -> Stopped process {pid} on port {port}")
            stopped = True
        except Exception as e:
            print(f"Warning: stop_media_server_on_port -> Failed to stop PID {pid}: {str(e)}")

    return stopped


def start_media_server_if_needed(port=8000):
    """如果需要，启动媒体服务器"""
    media_server_url = f"http://localhost:{port}"
    
    # 检查服务器是否已经在运行
    if check_media_server(media_server_url):
        print(f"Info: start_media_server_if_needed -> Media server already running on port {port}")
        return True

    status = get_media_server_status(media_server_url)
    if status:
        print(f"Info: start_media_server_if_needed -> Restarting stale media server on port {port}: {status}")
        stop_media_server_on_port(port)
        time.sleep(1)
    
    # 启动服务器进程
    try:
        server_script = os.path.join(os.path.dirname(__file__), 'server.py')
        
        if not os.path.exists(server_script):
            print(f"Error: start_media_server_if_needed -> Server script not found: {server_script}")
            return False
        
        creationflags = 0
        if sys.platform == 'win32':
            creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

        subprocess.Popen(
            [sys.executable, server_script],
            cwd=os.path.dirname(server_script),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags
        )
        
        # 等待服务器启动
        print(f"Info: start_media_server_if_needed -> Starting media server on port {port}...")
        for _ in range(10):  # 最多等待 10 秒
            time.sleep(1)
            if check_media_server(media_server_url):
                print(f"Info: start_media_server_if_needed -> Media server started successfully")
                return True
        
        print("Warning: start_media_server_if_needed -> Media server failed to start")
        return False
        
    except Exception as e:
        print(f"Error: start_media_server_if_needed -> {str(e)}")
        return False


if __name__ == "__main__":
    # 测试代码
    print("Testing VideoStreamHandler...")
    
    # 测试 URL 解析
    test_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    info = VideoInfo.parse_url(test_url)
    print(f"Parsed URL: {info}")
    
    # 测试格式猜测
    fmt = VideoInfo.guess_format(test_url)
    print(f"Guessed format: {fmt}")
    
    # 测试媒体服务器检查
    is_running = check_media_server()
    print(f"Media server running: {is_running}")
