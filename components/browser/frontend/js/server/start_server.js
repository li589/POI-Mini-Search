(function() {
  if (window.__qtVideoPatchInstalled) {
    return;
  }
  window.__qtVideoPatchInstalled = true;

  const MEDIA_SERVER = 'http://localhost:8000';
  const PATCH_FLAG = 'qtVideoPatchApplied';
  const MAX_RETRY_COUNT = 1;

  function toAbsoluteUrl(url) {
    try {
      return new URL(url, window.location.href).href;
    } catch (error) {
      return '';
    }
  }

  function isSameMediaServer(url) {
    return (
      url.startsWith(`${MEDIA_SERVER}/stream/`) ||
      url.startsWith(`${MEDIA_SERVER}/cache/`) ||
      url.startsWith(`${MEDIA_SERVER}/api/cache-media`)
    );
  }

  function buildFallbackUrl(url) {
    return `${MEDIA_SERVER}/stream/webm?url=${encodeURIComponent(url)}`;
  }

  function canUseNativePlayback(url) {
    const normalized = url.toLowerCase();
    if (normalized.includes('.webm')) {
      return true;
    }
    if (normalized.includes('.ogg') || normalized.includes('.ogv')) {
      return true;
    }
    return false;
  }

  function collectVideoSource(video) {
    const candidateList = [];

    if (video.dataset.qtOriginalSrc) {
      candidateList.push(video.dataset.qtOriginalSrc);
    }

    if (video.currentSrc) {
      candidateList.push(video.currentSrc);
    }
    if (video.src) {
      candidateList.push(video.src);
    }

    video.querySelectorAll('source').forEach((source) => {
      if (source.src) {
        candidateList.push(source.src);
      } else if (source.getAttribute('src')) {
        candidateList.push(source.getAttribute('src'));
      }
    });

    for (const candidate of candidateList) {
      const absoluteUrl = toAbsoluteUrl(candidate);
      if (!absoluteUrl) {
        continue;
      }
      if (absoluteUrl.startsWith('blob:') || absoluteUrl.startsWith('data:')) {
        continue;
      }
      if (isSameMediaServer(absoluteUrl)) {
        continue;
      }
      return absoluteUrl;
    }

    return '';
  }

  function patchVideo(video, forceReload) {
    if (!(video instanceof HTMLVideoElement)) {
      return;
    }

    const originalUrl = collectVideoSource(video);
    if (!originalUrl) {
      return;
    }

    if (canUseNativePlayback(originalUrl)) {
      return;
    }

    const fallbackUrl = buildFallbackUrl(originalUrl);
    const currentOriginal = video.dataset.qtOriginalSrc || '';
    const currentFallback = video.dataset.qtFallbackSrc || '';

    if (!forceReload && currentOriginal === originalUrl && currentFallback === fallbackUrl) {
      return;
    }

    video.dataset.qtOriginalSrc = originalUrl;
    video.dataset.qtFallbackSrc = fallbackUrl;
    video.dataset[PATCH_FLAG] = '1';
    video.crossOrigin = 'anonymous';
    video.preload = video.preload || 'auto';

    video.querySelectorAll('source').forEach((source) => {
      source.removeAttribute('src');
    });

    if (video.src !== fallbackUrl) {
      video.src = fallbackUrl;
    }
    video.load();
  }

  function scanVideos(forceReload) {
    document.querySelectorAll('video').forEach((video) => {
      patchVideo(video, forceReload);

      if (video.dataset.qtErrorBound === '1') {
        return;
      }

      video.dataset.qtErrorBound = '1';
      video.addEventListener('error', () => {
        const retryCount = Number(video.dataset.qtRetryCount || '0');
        if (retryCount >= MAX_RETRY_COUNT) {
          return;
        }
        video.dataset.qtRetryCount = String(retryCount + 1);
        patchVideo(video, true);
      });
    });
  }

  const nativeLoad = HTMLMediaElement.prototype.load;
  HTMLMediaElement.prototype.load = function() {
    if (this instanceof HTMLVideoElement) {
      patchVideo(this, false);
    }
    return nativeLoad.call(this);
  };

  const observer = new MutationObserver((mutations) => {
    let shouldRescan = false;

    for (const mutation of mutations) {
      if (mutation.type === 'childList') {
        if ([...mutation.addedNodes].some((node) => node.nodeType === Node.ELEMENT_NODE)) {
          shouldRescan = true;
          break;
        }
      }
      if (
        mutation.type === 'attributes' &&
        (mutation.attributeName === 'src' || mutation.attributeName === 'poster')
      ) {
        shouldRescan = true;
        break;
      }
    }

    if (shouldRescan) {
      scanVideos(true);
    }
  });

  observer.observe(document.documentElement || document.body, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ['src', 'poster']
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => scanVideos(true), { once: true });
  } else {
    scanVideos(true);
  }

  window.addEventListener('beforeunload', () => observer.disconnect(), { once: true });
})();
