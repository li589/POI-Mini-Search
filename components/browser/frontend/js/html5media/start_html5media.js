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

loadScriptWithXHR('http://localhost:8000/js/html5media/html5media-master/dist/api/1.2.2/html5media.min.js');
const Script2 = document.createElement('script');
Script2.src = 'http://localhost:8000/js/html5media/html5media-master/dist/api/1.2.2/html5media.min.js';
document.head.appendChild(Script2);
