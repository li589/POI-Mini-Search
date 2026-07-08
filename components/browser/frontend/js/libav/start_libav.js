function loadScriptWithFetch(url) {
    fetch(url)
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            return response.text();
        })
        .then(scriptText => {
            const script = document.createElement("script");
            script.type = "text/javascript";
            script.text = scriptText;
            document.head.appendChild(script);
            console.log("Script loaded successfully via Fetch.");
        })
        .catch(error => {
            console.error("Fetch error:", error);
        });
}

function loadScriptWithXHR(url) {
    const xhr = new XMLHttpRequest();
    xhr.open("GET", url, true);
    xhr.onreadystatechange = function () {
        if (xhr.readyState === 4) {
            if (xhr.status >= 200 && xhr.status < 300 || xhr.status === 0) {
                const script = document.createElement("script");
                script.type = "text/javascript";
                script.text = xhr.responseText;
                document.head.appendChild(script);
                console.log("Script loaded successfully via XHR.");
            } else {
                console.error(`HTTP error! status: ${xhr.status}`);
            }
        }
    };
    xhr.onerror = function () {
        console.error("Network error occurred while loading script.");
    };
    xhr.send();
}


// const js_path = 'http://localhost:8000/js/libav-6.5.7.1-default.js';
// loadScriptWithXHR(js_path);
// console.log(js_path);

const libavScript = document.createElement('script');
libavScript.src = 'http://localhost:8000/js/libav-6.5.7.1-default.js';
libavScript.onload = () => {
    console.log('LibAV loaded!');
    initializeLibAV();
};
libavScript.onerror = (err) => {
    console.error('Failed to load LibAV:', err);
};
document.head.appendChild(libavScript);

function initializeLibAV() {
    // 在此处执行依赖LibAV的代码
    const script2 = document.createElement('script');
    script2.textContent = `
        async function wasmVideoPlayer(url) {
            const LibAV = await LibAV.LibAV();
            const player = document.createElement('video');
            try {
                const response = await fetch(url);
                const data = await response.arrayBuffer();
                const decoded = LibAV.ff_decode(new Uint8Array(data));
                const blob = new Blob([decoded], {type: 'video/mp4'});
                player.src = URL.createObjectURL(blob);
                document.body.appendChild(player);
                player.play();
            } catch (err) {
                console.error('Video play failed:', err);
            }
        }
    `;
    document.body.appendChild(script2);
}
