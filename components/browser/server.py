import os
import sys
import json
import time
import hashlib
import tempfile
import subprocess
import threading
from pathlib import Path
from collections import deque
from urllib.parse import quote
from flask import Flask, request, Response, jsonify, send_file, send_from_directory
from flask_sock import Sock
from flask_cors import CORS
import socket
import signal

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from project_paths import browser_runtime_path, browser_frontend_path

######################媒体流服务器####################
app = Flask(__name__)
sock = Sock(app)
CORS(app, resources={r"/*": {"origins": "*"}})

# 全局配置
FRAME_QUEUE = deque(maxlen=60)  # 帧缓冲队列
STREAM_PROCS = {}  # 存储活动的流媒体进程
FFMPEG_PATH = None
FFMPEG_ENCODERS = None
SERVER_RUNNING = False
MEDIA_SERVER_API_VERSION = 5
MEDIA_SERVER_SIGNATURE = "browser-media-server-20250708"
CACHE_DIR = Path(tempfile.gettempdir()) / "easy_web_media_cache"
CACHE_LOCK = threading.Lock()
CACHE_FILE_EXTENSION = "webm"
CACHE_TTL_SECONDS = 6 * 60 * 60
FRONTEND_ROOT = browser_frontend_path()


@app.route('/app/')
@app.route('/app/<path:filename>')
def serve_app_page(filename='media_test.html'):
    """通过 HTTP 提供浏览器前端测试页，避免 file:// 下的跨域限制。"""
    return send_from_directory(str(FRONTEND_ROOT / 'pages'), filename)


@app.route('/js/<path:filename>')
def serve_frontend_js(filename):
    return send_from_directory(str(FRONTEND_ROOT / 'js'), filename)


def find_ffmpeg():
    """查找 FFmpeg 路径，优先使用系统最新版本"""
    global FFMPEG_PATH
    if FFMPEG_PATH:
        return FFMPEG_PATH
    
    import shutil
    
    # 优先在 PATH 中查找系统 FFmpeg（通常是最新版本）
    system_ffmpeg = shutil.which('ffmpeg')
    if system_ffmpeg:
        try:
            result = subprocess.run([system_ffmpeg, '-version'], capture_output=True, text=True, timeout=5)
            version_line = result.stdout.split('\n')[0] if result.stdout else ''
            # 检查版本是否足够新
            if any(v in version_line for v in ['version N-', 'version 4.', 'version 5.', 'version 6.', 'version 7.']):
                FFMPEG_PATH = system_ffmpeg
                print(f"Info: find_ffmpeg -> System FFmpeg: {FFMPEG_PATH}")
                return FFMPEG_PATH
        except:
            pass
    
    # 其次使用浏览器组件自带的 ffmpeg
    try:
        ext_ffmpeg = browser_runtime_path('ffmpeg', 'ffmpeg.exe' if sys.platform == 'win32' else 'ffmpeg')
        if os.path.exists(ext_ffmpeg):
            FFMPEG_PATH = str(ext_ffmpeg)
            print(f"Info: find_ffmpeg -> Bundled FFmpeg: {FFMPEG_PATH}")
            return FFMPEG_PATH
    except:
        pass
    
    print("Warning: find_ffmpeg -> FFmpeg not found.")
    return None

def get_video_info(url):
    """使用 ffprobe 获取视频元信息"""
    ffprobe_path = 'ffprobe'
    
    # 如果找到了 ffmpeg，尝试在同目录找 ffprobe
    if FFMPEG_PATH:
        ffprobe_candidate = Path(FFMPEG_PATH).with_name('ffprobe.exe' if sys.platform == 'win32' else 'ffprobe')
        if ffprobe_candidate.exists():
            ffprobe_path = str(ffprobe_candidate)
        else:
            import shutil
            sys_ffprobe = shutil.which('ffprobe')
            if sys_ffprobe:
                ffprobe_path = sys_ffprobe
    
    cmd = [
        ffprobe_path,
        '-v', 'quiet',
        '-print_format', 'json',
        '-show_streams',
        '-select_streams', 'v:0',
    ]
    cmd.extend(build_source_input_args(url))
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        info = json.loads(result.stdout)
        
        if 'streams' not in info or len(info['streams']) == 0:
            return None
        
        stream = info['streams'][0]
        fps = eval(stream.get('r_frame_rate', '30/1')) if 'r_frame_rate' in stream else 30
        
        return {
            'width': stream.get('width', 640),
            'height': stream.get('height', 480),
            'fps': fps,
            'duration': float(stream.get('duration', 0)),
            'codec': stream.get('codec_name', 'unknown')
        }
    except Exception as e:
        print(f"Error: get_video_info -> {str(e)}")
        return None


def get_ffmpeg_encoders():
    """返回当前 ffmpeg 可用编码器列表。"""
    global FFMPEG_ENCODERS
    if FFMPEG_ENCODERS is not None:
        return FFMPEG_ENCODERS

    try:
        result = subprocess.run(
            [FFMPEG_PATH, '-hide_banner', '-encoders'],
            capture_output=True,
            text=True,
            timeout=15
        )
        FFMPEG_ENCODERS = result.stdout or ''
    except Exception as e:
        print(f"Warning: get_ffmpeg_encoders -> {str(e)}")
        FFMPEG_ENCODERS = ''
    return FFMPEG_ENCODERS


def has_ffmpeg_encoder(encoder_name):
    """检查 ffmpeg 是否支持指定编码器。"""
    encoders_output = get_ffmpeg_encoders()
    return f" {encoder_name} " in encoders_output


def build_source_input_args(video_url):
    """根据源地址构造更稳妥的输入参数。"""
    normalized_url = (video_url or '').strip().lower()
    args = []
    if normalized_url.startswith(('http://', 'https://')):
        args.extend([
            '-reconnect', '1',
            '-reconnect_streamed', '1',
            '-reconnect_delay_max', '5',
        ])
    if normalized_url.endswith(('.m3u8', '.mpd')):
        args.extend(['-protocol_whitelist', 'file,http,https,tcp,tls,crypto'])
    args.extend(['-i', video_url])
    return args


def build_h264_codec_args():
    """选择可用的 H.264 编码器。"""
    if has_ffmpeg_encoder('libx264'):
        return ['-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'zerolatency', '-crf', '23']
    if has_ffmpeg_encoder('libx265'):
        return ['-c:v', 'libx265', '-preset', 'fast']
    if has_ffmpeg_encoder('h264_qsv'):
        return ['-c:v', 'h264_qsv']
    if has_ffmpeg_encoder('h264_nvenc'):
        return ['-c:v', 'h264_nvenc', '-preset', 'fast']
    return ['-c:v', 'h264']


def build_h265_codec_args():
    """选择可用的 H.265/HEVC 编码器。"""
    if has_ffmpeg_encoder('libx265'):
        return ['-c:v', 'libx265', '-preset', 'fast', '-crf', '28']
    if has_ffmpeg_encoder('hevc_qsv'):
        return ['-c:v', 'hevc_qsv']
    if has_ffmpeg_encoder('hevc_nvenc'):
        return ['-c:v', 'hevc_nvenc', '-preset', 'fast']
    if has_ffmpeg_encoder('libx264'):
        return ['-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'zerolatency']
    return ['-c:v', 'libx264', '-preset', 'veryfast']


def build_vp9_codec_args():
    """VP9 编码器参数（高质量低延迟）。"""
    if has_ffmpeg_encoder('libvpx-vp9'):
        return ['-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '4', '-b:v', '0']
    if has_ffmpeg_encoder('libvpx'):
        return ['-c:v', 'libvpx', '-deadline', 'realtime', '-cpu-used', '5', '-b:v', '1M']
    return None


def build_av1_codec_args():
    """AV1 编码器参数。"""
    if has_ffmpeg_encoder('libaom-av1'):
        return ['-c:v', 'libaom-av1', '-cpu-used', '6', '-b:v', '0']
    if has_ffmpeg_encoder('libsvtav1'):
        return ['-c:v', 'libsvtav1', '-preset', 'fast']
    return None


def build_aac_codec_args():
    """选择当前 ffmpeg 可用的 AAC 音频编码方案。"""
    if has_ffmpeg_encoder('libvo_aacenc'):
        return ['-c:a', 'libvo_aacenc']
    if has_ffmpeg_encoder('aac'):
        return ['-c:a', 'aac', '-strict', '-2']
    if has_ffmpeg_encoder('libmp3lame'):
        # 作为兼容兜底，避免因为缺少 AAC 而完全无法转码。
        return ['-c:a', 'libmp3lame']
    return ['-an']


def log_ffmpeg_failure(context, completed_process):
    stderr = (completed_process.stderr or '').strip() or 'Unknown FFmpeg error'
    print(f"Error: {context} -> FFmpeg failed [{completed_process.returncode}]: {stderr}")

def generate_ffmpeg_command(video_url, width=None, height=None, fps=30, format='mp4', quality='medium'):
    """生成 FFmpeg 转码命令
    
    Args:
        video_url: 视频URL
        width: 输出宽度
        height: 输出高度
        fps: 帧率
        format: 输出格式 (mp4, webm, hls, dash, ts, flv)
        quality: 质量预设 (low, medium, high)
    """
    filters = []
    
    # 质量预设
    crf_values = {'low': '28', 'medium': '23', 'high': '18'}
    crf = crf_values.get(quality, '23')
    video_bitrate = {'low': '500k', 'medium': '1M', 'high': '2M'}.get(quality, '1M')
    
    if width and height:
        filters.append(f'scale={width}:{height}:force_original_aspect_ratio=decrease')
    elif height:
        filters.append(f'scale=-2:{height}')
    
    cmd = [
        FFMPEG_PATH,
        '-nostats',
        '-loglevel', 'error',
    ]
    
    # 添加协议白名单以支持更多协议
    cmd.extend(build_source_input_args(video_url))
    cmd.extend([
        '-vsync', 'cfr',
        '-r', str(fps),
    ])
    
    if filters:
        cmd.extend(['-vf', ','.join(filters)])
    
    # 根据格式配置转码参数
    if format == 'hls':
        video_codec = build_h264_codec_args()
        if 'libx264' in video_codec:
            video_codec.extend(['-crf', crf])
        cmd.extend(video_codec)
        cmd.extend(build_aac_codec_args())
        cmd.extend([
            '-f', 'hls',
            '-hls_time', '6',
            '-hls_list_size', '0',
            '-hls_segment_filename', '-',
            '-hls_flags', 'delete_segments+omit_endlist',
            '-'
        ])
    elif format == 'dash':
        video_codec = build_h264_codec_args()
        if 'libx264' in video_codec:
            video_codec.extend(['-crf', crf])
        cmd.extend(video_codec)
        cmd.extend(build_aac_codec_args())
        cmd.extend([
            '-f', 'dash',
            '-adaptation_sets', 'id=0,streams=v', 'id=1,streams=a',
            '-'
        ])
    elif format == 'ts':
        video_codec = build_h264_codec_args()
        if 'libx264' in video_codec:
            video_codec.extend(['-crf', crf])
        cmd.extend(video_codec)
        cmd.extend(build_aac_codec_args())
        cmd.extend([
            '-f', 'mpegts',
            '-'
        ])
    elif format == 'flv':
        cmd.extend(['-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'zerolatency', '-crf', crf])
        cmd.extend(build_aac_codec_args())
        cmd.extend([
            '-f', 'flv',
            '-'
        ])
    elif format == 'webm':
        vp9_args = build_vp9_codec_args()
        if vp9_args:
            cmd.extend(vp9_args)
            cmd.extend(['-c:a', 'libopus', '-b:a', '128k'])
        else:
            cmd.extend([
                '-c:v', 'libvpx',
                '-deadline', 'realtime',
                '-cpu-used', '5',
                '-b:v', video_bitrate,
                '-c:a', 'libvorbis',
            ])
        cmd.extend(['-f', 'webm', '-'])
    else:  # mp4 流式输出
        video_codec = build_h264_codec_args()
        if 'libx264' in video_codec:
            video_codec.extend(['-crf', crf])
        cmd.extend(video_codec)
        cmd.extend(build_aac_codec_args())
        cmd.extend([
            '-f', 'mp4',
            '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
            '-'
        ])
    
    return cmd


def ensure_cache_dir():
    """确保缓存目录存在。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR


def cleanup_stale_cache_files():
    """清理过期缓存文件。"""
    ensure_cache_dir()
    now = time.time()

    for path in CACHE_DIR.iterdir():
        if not path.is_file():
            continue
        if now - path.stat().st_mtime <= CACHE_TTL_SECONDS:
            continue
        try:
            path.unlink()
        except Exception as e:
            print(f"Warning: cleanup_stale_cache_files -> {str(e)}")


def build_cache_key(video_url):
    """根据源地址生成缓存键。"""
    return hashlib.sha256(video_url.encode('utf-8')).hexdigest()[:24]


def get_cache_file_path(cache_key):
    """返回缓存文件路径。"""
    return CACHE_DIR / f"{cache_key}.{CACHE_FILE_EXTENSION}"


def get_cache_url(cache_key):
    """返回缓存文件播放地址。"""
    return f"/cache/{cache_key}"


def get_stream_url(video_url, format_type='webm'):
    """返回实时转码流地址。"""
    return f"/stream/{format_type}?url={quote(video_url, safe='')}"


def should_use_streaming_response(video_url, declared_format=None, video_info=None):
    """判断当前媒体是否更适合直接走实时流，而不是先缓存为本地文件。"""
    normalized_url = (video_url or '').strip().lower()
    normalized_format = (declared_format or '').strip().lower()
    if normalized_format in {'hls', 'dash'}:
        return True
    if normalized_url.endswith(('.m3u8', '.mpd')):
        return True
    if video_info and float(video_info.get('duration', 0) or 0) <= 0:
        return True
    return False


def build_cache_ffmpeg_command(video_url, output_path):
    """生成将远程视频缓存为本地 WebM 文件的 FFmpeg 命令。"""
    cmd = [
        FFMPEG_PATH,
        '-y',
        '-nostats',
        '-loglevel', 'error',
    ]
    cmd.extend(build_source_input_args(video_url))
    cmd.extend([
        '-map', '0:v:0',
        '-map', '0:a:0?',
        '-c:v', 'libvpx',
        '-deadline', 'good',
        '-cpu-used', '2',
        '-b:v', '1M',
        '-c:a', 'libvorbis',
        '-f', 'webm',
        str(output_path)
    ])
    return cmd


def prepare_cached_media(video_url):
    """将远程媒体完整缓存为临时文件，供稳定播放和拖动。"""
    ensure_cache_dir()
    cleanup_stale_cache_files()

    cache_key = build_cache_key(video_url)
    cache_path = get_cache_file_path(cache_key)
    temp_path = cache_path.with_suffix(f".{CACHE_FILE_EXTENSION}.tmp")

    with CACHE_LOCK:
        if cache_path.exists() and cache_path.stat().st_size > 0:
            os.utime(cache_path, None)
            return cache_key, cache_path, True

        if temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass

        ffmpeg_cmd = build_cache_ffmpeg_command(video_url, temp_path)
        print(f"Info: prepare_cached_media -> Caching media: {' '.join(ffmpeg_cmd)}")

        result = subprocess.run(
            ffmpeg_cmd,
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
        )

        if result.returncode != 0:
            log_ffmpeg_failure('prepare_cached_media', result)
            stderr = (result.stderr or '').strip() or 'Unknown FFmpeg error'
            raise RuntimeError(stderr)

        if not temp_path.exists() or temp_path.stat().st_size <= 0:
            raise RuntimeError("Cached media file was not created")

        os.replace(temp_path, cache_path)
        return cache_key, cache_path, False

def cleanup_stream(stream_id):
    """清理流媒体进程"""
    global STREAM_PROCS
    if stream_id in STREAM_PROCS:
        proc = STREAM_PROCS[stream_id]
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        del STREAM_PROCS[stream_id]
        print(f"Info: cleanup_stream -> Stream {stream_id} cleaned up")

# 路由：视频信息
@app.route('/api/info')
def api_video_info():
    """获取视频信息"""
    url = request.args.get('url')
    if not url:
        return jsonify({'error': 'Missing URL parameter'}), 400
    
    info = get_video_info(url)
    if info:
        return jsonify(info)
    else:
        return jsonify({'error': 'Failed to get video info'}), 500


@app.route('/api/cache-media', methods=['POST'])
def cache_media():
    """将远程媒体缓存为本地临时文件。"""
    payload = request.get_json(silent=True) or {}
    video_url = payload.get('url') or request.args.get('url')
    declared_format = payload.get('format') or request.args.get('format')
    if not video_url:
        return jsonify({'error': 'Missing URL parameter'}), 400

    try:
        video_info = get_video_info(video_url)
        if should_use_streaming_response(video_url, declared_format, video_info):
            stream_url = request.host_url.rstrip('/') + get_stream_url(video_url, 'webm')
            return jsonify({
                'status': 'ok',
                'cache_key': None,
                'cache_url': stream_url,
                'cached_path': None,
                'reused': False,
                'target_format': 'webm',
                'delivery': 'stream'
            })

        cache_key, cache_path, reused = prepare_cached_media(video_url)
        return jsonify({
            'status': 'ok',
            'cache_key': cache_key,
            'cache_url': request.host_url.rstrip('/') + get_cache_url(cache_key),
            'cached_path': str(cache_path),
            'reused': reused,
            'target_format': CACHE_FILE_EXTENSION,
            'delivery': 'cache'
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"Error: cache_media -> {str(e)}", flush=True)
        return jsonify({'error': str(e)}), 500


@app.route('/cache/<cache_key>')
def serve_cached_media(cache_key):
    """播放缓存文件，支持 Range 以实现稳定拖动。"""
    cache_path = get_cache_file_path(cache_key)
    if not cache_path.exists() or cache_path.stat().st_size <= 0:
        return Response("Cached media not found", status=404)

    response = send_file(
        str(cache_path),
        mimetype='video/webm',
        conditional=True,
        download_name=cache_path.name,
        max_age=0
    )
    response.headers['Accept-Ranges'] = 'bytes'
    response.headers['Cache-Control'] = 'no-cache'
    return response

# 路由：视频转码流（HTTP）
@app.route('/stream/<format_type>', methods=['GET', 'HEAD'])
def video_stream(format_type):
    """视频转码流（HTTP GET）"""
    video_url = request.args.get('url')
    if not video_url:
        return Response("Missing URL parameter", status=400)

    # 强制将所有格式转码为 webm，因为 Qt WebEngine 原生支持 WebM
    format_type = 'webm'

    mime_types = {
        'mp4': 'video/mp4',
        'hls': 'application/x-mpegURL',
        'dash': 'application/dash+xml',
        'webm': 'video/webm'
    }
    response_headers = {
        'Cache-Control': 'no-cache',
        'Content-Disposition': 'inline'
    }

    # HEAD 只返回流的元信息，避免提前启动 FFmpeg 导致后续 GET 复用到堵塞的进程。
    if request.method == 'HEAD':
        return Response(
            status=200,
            mimetype=mime_types.get(format_type, 'video/mp4'),
            headers=response_headers
        )
    
    # 生成流 ID
    stream_id = f"{hash(video_url)}_{format_type}"
    
    # 如果已有相同流，复用
    if stream_id in STREAM_PROCS and STREAM_PROCS[stream_id].poll() is None:
        print(f"Info: video_stream -> Reusing existing stream: {stream_id}")
    else:
        cleanup_stream(stream_id)
        # 获取视频信息
        info = get_video_info(video_url) or {}
        
        # 生成 FFmpeg 命令
        ffmpeg_cmd = generate_ffmpeg_command(
            video_url,
            width=info.get('width'),
            height=info.get('height'),
            fps=info.get('fps', 30),
            format=format_type
        )
        
        print(f"Info: video_stream -> Starting FFmpeg: {' '.join(ffmpeg_cmd)}")
        
        # 启动 FFmpeg 进程
        try:
            proc = subprocess.Popen(
                ffmpeg_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
            )
            time.sleep(0.2)
            if proc.poll() is not None:
                stderr_output = ''
                if proc.stderr is not None:
                    stderr_output = proc.stderr.read().decode('utf-8', errors='replace').strip()
                cleanup_stream(stream_id)
                print(f"Error: video_stream -> FFmpeg exited immediately: {stderr_output or 'Unknown FFmpeg error'}")
                return Response(
                    f"Failed to start stream: {stderr_output or 'Unknown FFmpeg error'}",
                    status=500
                )
            STREAM_PROCS[stream_id] = proc
        except Exception as e:
            print(f"Error: video_stream -> {str(e)}")
            return Response(f"Failed to start stream: {str(e)}", status=500)
    
    # 创建流式响应
    def generate():
        proc = STREAM_PROCS.get(stream_id)
        if not proc:
            return
        
        try:
            while True:
                chunk = proc.stdout.read(8 * 1024)
                if not chunk:
                    if proc.poll() is None:
                        time.sleep(0.01)
                        continue
                    break
                yield chunk
        except Exception as e:
            print(f"Error: generate -> {str(e)}")
        finally:
            cleanup_stream(stream_id)
    
    return Response(
        generate(),
        mimetype=mime_types.get(format_type, 'video/mp4'),
        headers=response_headers,
        direct_passthrough=True
    )

# WebSocket：实时帧流
@sock.route('/stream')
def websocket_stream(ws):
    """WebSocket 视频帧流"""
    video_url = request.args.get('url')
    if not video_url:
        ws.close(code=1008, reason='Missing URL parameter')
        return
    
    try:
        # 获取视频信息
        info = get_video_info(video_url) or {'fps': 30, 'width': 640, 'height': 480}
        fps = info.get('fps', 30)
        
        # 启动 FFmpeg 进程（输出 JPEG 帧）
        ffmpeg_cmd = [
            FFMPEG_PATH,
            '-protocol_whitelist', 'file,http,https,tcp,tls',
            '-re',
            '-i', video_url,
            '-vf', f'fps={fps},scale=640:480',
            '-f', 'image2pipe',
            '-c:v', 'mjpeg',
            '-q:v', '5',
            '-vsync', 'cfr',
            '-'
        ]
        
        proc = subprocess.Popen(
            ffmpeg_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=1024*1024,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
        )
        
        stream_id = f"ws_{hash(video_url)}"
        STREAM_PROCS[stream_id] = proc
        
        frame_interval = 1.0 / fps
        last_frame_time = time.time()
        
        try:
            while proc.poll() is None:
                # 读取一帧
                chunk = proc.stdout.read(1024 * 1024)
                if not chunk:
                    break
                
                # 控制帧率
                elapsed = time.time() - last_frame_time
                sleep_time = max(0, frame_interval - elapsed)
                if sleep_time > 0:
                    time.sleep(sleep_time)
                
                # 发送帧
                try:
                    ws.send(chunk, binary=True)
                    last_frame_time = time.time()
                except Exception as e:
                    print(f"Error: ws.send -> {str(e)}")
                    break
                    
        except Exception as e:
            print(f"Error: websocket_stream -> {str(e)}")
        finally:
            cleanup_stream(stream_id)
            if proc.poll() is None:
                proc.terminate()
            
    except Exception as e:
        print(f"Error: websocket_stream -> {str(e)}")
        try:
            ws.send(json.dumps({'error': str(e)}))
        finally:
            ws.close(code=1011, reason=str(e))

# 路由：健康检查
@app.route('/health')
def health_check():
    """健康检查"""
    return jsonify({
        'status': 'ok',
        'active_streams': len(STREAM_PROCS),
        'ffmpeg_path': FFMPEG_PATH,
        'api_version': MEDIA_SERVER_API_VERSION,
        'cache_dir': str(CACHE_DIR),
        'server_signature': MEDIA_SERVER_SIGNATURE,
        'port': int(os.environ.get('PORT', os.environ.get('BROWSER_MEDIA_PORT', 18080))),
        'media_server': request.host_url.rstrip('/'),
    })

# 路由：停止流
@app.route('/api/stop', methods=['POST'])
def stop_stream():
    """停止活动的流"""
    stream_id = request.json.get('stream_id') if request.json else None
    if stream_id and stream_id in STREAM_PROCS:
        cleanup_stream(stream_id)
        return jsonify({'status': 'stopped'})
    return jsonify({'status': 'not_found'}), 404

def signal_handler(signum, frame):
    """信号处理 - 清理所有流"""
    global SERVER_RUNNING
    print("Info: signal_handler -> Received signal, cleaning up...")
    SERVER_RUNNING = False
    
    for stream_id in list(STREAM_PROCS.keys()):
        cleanup_stream(stream_id)
    
    sys.exit(0)

def start_server(port=18080, host='127.0.0.1', use_ssl=False, debug=False):
    """启动媒体流服务器"""
    global SERVER_RUNNING
    
    # 查找 FFmpeg
    if not find_ffmpeg():
        print("Error: start_server -> FFmpeg not found, server cannot start")
        return False
    
    # 注册信号处理
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    SERVER_RUNNING = True
    
    try:
        print(f"Info: start_server -> Starting media server on {host}:{port}")
        
        if use_ssl:
            # SSL 模式（需要证书）
            context = ('cert.pem', 'key.pem')
        else:
            context = None
        
        # 使用 Werkzeug 服务器
        app.run(
            host=host,
            port=port,
            threaded=True,
            ssl_context=context,
            debug=debug
        )
        
        return True
    except Exception as e:
        print(f"Error: start_server -> {str(e)}")
        return False

if __name__ == "__main__":
    default_port = int(os.environ.get('PORT', os.environ.get('BROWSER_MEDIA_PORT', 18080)))
    PORT = default_port
    start_server(port=PORT, debug=True)
