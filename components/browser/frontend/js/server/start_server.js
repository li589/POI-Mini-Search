(function() {
  if (window.__qtVideoPatchInstalled) {
    return;
  }
  window.__qtVideoPatchInstalled = true;

  const MEDIA_SERVER = window.__qtMediaServer || `${window.location.protocol}//${window.location.host}` || 'http://127.0.0.1:18080';
  const PATCH_FLAG = 'qtVideoPatchApplied';

  // 视频格式检测
  const NATIVE_FORMATS = ['.webm', '.ogg', '.ogv', '.mp4', '.mov', '.avi', '.mkv'];
  const HLS_FORMATS = ['.m3u8', 'application/x-mpegurl', 'hls'];
  const DASH_FORMATS = ['.mpd', 'application/dash+xml', 'dash'];

  function toAbsoluteUrl(url) {
    try {
      return new URL(url, window.location.href).href;
    } catch (error) {
      return '';
    }
  }

  function isSameMediaServer(url) {
    if (!url) return false;
    return (
      url.startsWith(`${MEDIA_SERVER}/stream/`) ||
      url.startsWith(`${MEDIA_SERVER}/cache/`) ||
      url.startsWith(`${MEDIA_SERVER}/api/`)
    );
  }

  function isNativeFormat(url) {
    if (!url) return false;
    const normalized = url.toLowerCase();
    return NATIVE_FORMATS.some(fmt => normalized.includes(fmt));
  }

  function isHLSFormat(url) {
    if (!url) return false;
    const normalized = url.toLowerCase();
    return HLS_FORMATS.some(fmt => normalized.includes(fmt));
  }

  function isDASHFormat(url) {
    if (!url) return false;
    const normalized = url.toLowerCase();
    return DASH_FORMATS.some(fmt => normalized.includes(fmt));
  }

  function getVideoType(url) {
    if (!url) return 'unknown';
    if (isNativeFormat(url)) return 'native';
    if (isHLSFormat(url)) return 'hls';
    if (isDASHFormat(url)) return 'dash';
    return 'transcode';
  }

  function collectVideoSource(video) {
    if (!(video instanceof HTMLVideoElement)) {
      return '';
    }

    // 如果已经有原始源且已处理过，不再重复处理
    if (video.dataset[PATCH_FLAG]) {
      return '';
    }

    const candidateList = [];

    // 优先从 source 元素获取
    video.querySelectorAll('source').forEach((source) => {
      const src = source.src || source.getAttribute('src');
      if (src) {
        candidateList.push(src);
      }
    });

    // 从 video 标签的 src 属性获取
    if (video.src && video.src !== window.location.href) {
      candidateList.push(video.src);
    }

    for (const candidate of candidateList) {
      const absoluteUrl = toAbsoluteUrl(candidate);
      if (!absoluteUrl) continue;
      // 跳过 blob、data、媒体服务器的 URL
      if (absoluteUrl.startsWith('blob:') || absoluteUrl.startsWith('data:')) continue;
      if (isSameMediaServer(absoluteUrl)) continue;
      return absoluteUrl;
    }

    return '';
  }

  function buildTranscodeUrl(url, format) {
    return `${MEDIA_SERVER}/stream/${format || 'webm'}?url=${encodeURIComponent(url)}`;
  }

  // 加载 HLS.js
  function loadHlsJs() {
    return new Promise((resolve, reject) => {
      if (window.Hls) {
        resolve();
        return;
      }
      // 检查是否已加载
      if (document.querySelector('script[src*="hls.js"]')) {
        // 等待加载完成
        const checkInterval = setInterval(() => {
          if (window.Hls) {
            clearInterval(checkInterval);
            resolve();
          }
        }, 100);
        setTimeout(() => {
          clearInterval(checkInterval);
          reject(new Error('HLS.js load timeout'));
        }, 10000);
        return;
      }
      const script = document.createElement('script');
      script.src = 'https://cdn.jsdelivr.net/npm/hls.js@1.4.12/dist/hls.min.js';
      script.onload = resolve;
      script.onerror = () => reject(new Error('Failed to load HLS.js'));
      document.head.appendChild(script);
    });
  }

  // 播放 HLS 流
  function playHLS(video, url) {
    if (video.dataset.hlsPlaying === '1') {
      return;
    }

    video.dataset.hlsPlaying = '1';
    video.crossOrigin = 'anonymous';

    // 清除 source 元素
    video.querySelectorAll('source').forEach(s => s.remove());

    // Safari 原生支持 HLS
    if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = url;
      video.play().catch(console.error);
      return;
    }

    // 使用 HLS.js
    if (window.Hls && window.Hls.isSupported()) {
      try {
        // 销毁旧的播放器
        if (video._qtHls) {
          video._qtHls.destroy();
        }

        const hls = new window.Hls({
          enableWorker: true,
          lowLatencyMode: false,
          backBufferLength: 90,
          maxBufferLength: 30,
          maxMaxBufferLength: 600
        });

        hls.loadSource(url);
        hls.attachMedia(video);

        hls.on(window.Hls.Events.ERROR, function(event, data) {
          if (data.fatal) {
            console.error('HLS fatal error:', data.type);
            switch (data.type) {
              case window.Hls.ErrorTypes.NETWORK_ERROR:
                hls.startLoad();
                break;
              case window.Hls.ErrorTypes.MEDIA_ERROR:
                hls.recoverMediaError();
                break;
              default:
                hls.destroy();
                video.dataset.hlsPlaying = '0';
                break;
            }
          }
        });

        hls.on(window.Hls.Events.MANIFEST_PARSED, function() {
          video.play().catch(console.error);
        });

        video._qtHls = hls;
      } catch (e) {
        console.error('HLS.js init error:', e);
      }
    } else {
      console.log('HLS not supported, skipping');
    }
  }

  // 播放 DASH 流
  function playDASH(video, url) {
    if (video.dataset.dashPlaying === '1') {
      return;
    }

    video.dataset.dashPlaying = '1';
    video.crossOrigin = 'anonymous';

    video.querySelectorAll('source').forEach(s => s.remove());

    if (window.dashjs && window.dashjs.MediaPlayer) {
      try {
        if (video._qtDash) {
          video._qtDash.reset();
        }

        const player = window.dashjs.MediaPlayer.create();
        player.initialize(video, null, false);
        player.attachSource(url);
        video._qtDash = player;
      } catch (e) {
        console.error('DASH init error:', e);
      }
    } else {
      console.log('dash.js not loaded, skipping DASH');
    }
  }

  // 处理视频元素
  function patchVideo(video) {
    if (!(video instanceof HTMLVideoElement)) {
      return;
    }

    // 跳过已处理的视频
    if (video.dataset[PATCH_FLAG]) {
      return;
    }

    const originalUrl = collectVideoSource(video);
    if (!originalUrl) {
      return;
    }

    const videoType = getVideoType(originalUrl);
    video.dataset[PATCH_FLAG] = '1';
    video.dataset.originalUrl = originalUrl;

    console.log(`[VideoPatch] Found video: ${originalUrl}, type: ${videoType}`);

    switch (videoType) {
      case 'hls':
        playHLS(video, originalUrl);
        break;
      case 'dash':
        playDASH(video, originalUrl);
        break;
      case 'native':
        // 原生支持，保持原样
        break;
      case 'transcode':
      default:
        video.src = buildTranscodeUrl(originalUrl, 'webm');
        video.load();
        break;
    }
  }

  // 扫描页面上的视频
  function scanVideos() {
    document.querySelectorAll('video').forEach(patchVideo);
  }

  // 初始化
  function init() {
    // 立即扫描现有视频
    scanVideos();

    // 监听新视频元素
    const observer = new MutationObserver((mutations) => {
      for (const mutation of mutations) {
        if (mutation.type === 'childList') {
          for (const node of mutation.addedNodes) {
            if (node.nodeType === Node.ELEMENT_NODE) {
              if (node.tagName === 'VIDEO') {
                patchVideo(node);
              }
              node.querySelectorAll?.('video').forEach(patchVideo);
            }
          }
        }
      }
    });

    observer.observe(document.documentElement, {
      subtree: true,
      childList: true
    });

    // 预加载 HLS.js（但不阻塞）
    loadHlsJs().catch(console.error);
  }

  // 页面加载完成后初始化
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }

  // 暴露调试接口
  window.__qtVideoDebug = {
    getVideos: () => [...document.querySelectorAll('video')].map(v => ({
      src: v.src,
      originalUrl: v.dataset.originalUrl,
      type: getVideoType(v.dataset.originalUrl || v.src),
      hlsPlaying: v.dataset.hlsPlaying,
      dashPlaying: v.dataset.dashPlaying
    })),
    rescan: scanVideos
  };

  console.log('[QtVideoPatch] Video patch installed');
})();
