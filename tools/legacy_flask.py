import os
import sys
import json
import time
import subprocess
from pathlib import Path
from flask import Flask

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from project_paths import browser_runtime_path

class FFmpegSubprocess:
    def __init__(self):
        self.ffmpeg_path = self.find_ffmpeg()
        self.video_info = {
                            'fps': 30, 
                            'width': 640, 
                            'height': 480
                        }
    
    def find_ffmpeg(self):
        """查找ffmpeg路径"""
        if sys.platform == 'win32':# Windows查找逻辑
            possible_paths = [
                str(browser_runtime_path('ffmpeg', 'ffmpeg.exe').resolve()),
                os.path.join(os.environ['PATH'], 'ffmpeg', 'bin', 'ffmpeg.exe'),
                os.path.join(os.getcwd(), 'ffmpeg.exe'),
                os.path.expanduser('~\\ffmpeg\\bin\\ffmpeg.exe'),
                r'C:\ffmpeg\bin\ffmpeg.exe'
            ]
        else:# Linux/MacOS查找逻辑
            possible_paths = [
                str(browser_runtime_path('ffmpeg', 'ffmpeg').resolve()),
                '/usr/bin/ffmpeg',
                '/usr/local/bin/ffmpeg',
                os.path.expanduser('~/bin/ffmpeg')
            ]

        for path in possible_paths:
            if os.path.exists(path):
                print(f"Info: find_ffmpge -> FFmpge Path: {path}")
                return path
        print("Warning: find_ffmpge -> ffmpeg not found.")
        return None

    def generate_ffmpeg_command(self, video_url, width=None, height=None, fps=None):
        """生成 FFmpeg 命令"""
        cmd = [
            self.ffmpeg_path,
            '-protocol_whitelist', 'file,http,https,tcp,tls',
            '-i', video_url,
            '-f', 'image2pipe',
            '-c:v', 'mjpeg',
            '-q:v', '0',          # 最高JPEG质量
            '-vsync', 'vfr',       # 可变帧率更高效[4](@ref)
            '-threads', '4',       # 多线程加速[7](@ref)
            '-bufsize', '512k',    # 优化网络缓存[8](@ref)
            '-vf', f'fps={fps or 30},scale={width or 640}:{height or 480}',
            '-r', str(fps or 30),  # 强制输出帧率[2](@ref)
            '-vframes', '500',     # 预生成帧数限制
            '-y',                  # 覆盖已有文件
            'pipe:1'               # 明确输出到标准输出
        ]
        cmd += ['2>', 'ffmpeg_error.log'] # 错误重定向
        return cmd

    def get_video_info(self, url):
        """使用ffprobe获取视频元信息"""
        cmd = [
            self.ffmpeg_path.replace('ffmpeg', 'ffprobe'),
            '-v', 'error',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height,r_frame_rate,duration',
            '-of', 'json',
            url
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            info = json.loads(result.stdout)
            print(f"Info: FFmpeg info: {info}")
            stream = info['streams'][0]
            self.video_info = {
                'width': stream['width'],
                'height': stream['height'],
                'fps': eval(stream['r_frame_rate']),
                'duration': float(stream['duration'])
            }
            return self.video_info
        except Exception as e:
            print(f"获取视频信息失败: {str(e)}")
            return self.video_info

