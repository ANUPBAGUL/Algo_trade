"""
dashboard/console.py
--------------------
Web-based console viewer that streams logs to browser in real-time.
"""

import os
import time
from flask import Flask, render_template_string, Response

app = Flask(__name__)

# HTML template for console viewer
CONSOLE_HTML = """
<!DOCTYPE html>
<html>
<head>
    <title>AlgoGT Console</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }
        body {
            background: #0d1117;
            color: #c9d1d9;
            font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
            font-size: 13px;
            line-height: 1.5;
        }
        .header {
            background: #161b22;
            border-bottom: 1px solid #30363d;
            padding: 12px 20px;
            position: fixed;
            top: 0;
            left: 0;
            right: 0;
            z-index: 100;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .header h1 {
            font-size: 16px;
            font-weight: 600;
            color: #58a6ff;
        }
        .header .controls {
            display: flex;
            gap: 10px;
        }
        .header button {
            background: #21262d;
            border: 1px solid #30363d;
            color: #c9d1d9;
            padding: 6px 12px;
            border-radius: 6px;
            cursor: pointer;
            font-size: 12px;
        }
        .header button:hover {
            background: #30363d;
        }
        .header .status {
            display: inline-block;
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #3fb950;
            margin-right: 8px;
            animation: pulse 2s infinite;
        }
        @keyframes pulse {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.5; }
        }
        .console {
            margin-top: 50px;
            padding: 20px;
            height: calc(100vh - 50px);
            overflow-y: auto;
            white-space: pre-wrap;
            word-wrap: break-word;
        }
        .log-line {
            margin: 2px 0;
        }
        .log-line.INFO {
            color: #58a6ff;
        }
        .log-line.WARNING {
            color: #d29922;
        }
        .log-line.ERROR {
            color: #f85149;
        }
        .log-line.CRITICAL {
            color: #ff6b6b;
            font-weight: bold;
        }
        .log-line.DEBUG {
            color: #8b949e;
        }
        ::-webkit-scrollbar {
            width: 10px;
        }
        ::-webkit-scrollbar-track {
            background: #0d1117;
        }
        ::-webkit-scrollbar-thumb {
            background: #30363d;
            border-radius: 5px;
        }
        ::-webkit-scrollbar-thumb:hover {
            background: #484f58;
        }
    </style>
</head>
<body>
    <div class="header">
        <h1>
            <span class="status"></span>
            AlgoGT Trading System Console
        </h1>
        <div class="controls">
            <button onclick="clearConsole()">Clear</button>
            <button onclick="toggleAutoScroll()">Auto-scroll: <span id="autoscroll-status">ON</span></button>
            <button onclick="window.open('http://127.0.0.1:5050', '_blank')">Dashboard</button>
        </div>
    </div>
    <div class="console" id="console"></div>

    <script>
        let autoScroll = true;
        const consoleDiv = document.getElementById('console');
        const eventSource = new EventSource('/stream');

        eventSource.onmessage = function(event) {
            const line = event.data;
            const logLine = document.createElement('div');
            logLine.className = 'log-line';
            
            // Detect log level and apply color
            if (line.includes('[INFO]')) {
                logLine.className += ' INFO';
            } else if (line.includes('[WARNING]') || line.includes('[WARN]')) {
                logLine.className += ' WARNING';
            } else if (line.includes('[ERROR]')) {
                logLine.className += ' ERROR';
            } else if (line.includes('[CRITICAL]')) {
                logLine.className += ' CRITICAL';
            } else if (line.includes('[DEBUG]')) {
                logLine.className += ' DEBUG';
            }
            
            logLine.textContent = line;
            consoleDiv.appendChild(logLine);
            
            // Auto-scroll to bottom
            if (autoScroll) {
                consoleDiv.scrollTop = consoleDiv.scrollHeight;
            }
            
            // Keep only last 1000 lines
            while (consoleDiv.children.length > 1000) {
                consoleDiv.removeChild(consoleDiv.firstChild);
            }
        };

        eventSource.onerror = function() {
            const errorLine = document.createElement('div');
            errorLine.className = 'log-line ERROR';
            errorLine.textContent = '[ERROR] Connection to log stream lost. Reconnecting...';
            consoleDiv.appendChild(errorLine);
        };

        function clearConsole() {
            consoleDiv.innerHTML = '';
        }

        function toggleAutoScroll() {
            autoScroll = !autoScroll;
            document.getElementById('autoscroll-status').textContent = autoScroll ? 'ON' : 'OFF';
        }

        // Keyboard shortcuts
        document.addEventListener('keydown', function(e) {
            if (e.ctrlKey && e.key === 'l') {
                e.preventDefault();
                clearConsole();
            }
        });
    </script>
</body>
</html>
"""

LOG_FILE = "logs/engine.log"

def tail_log_file():
    """Generator that yields new log lines as they appear."""
    # Create logs directory if it doesn't exist
    os.makedirs("logs", exist_ok=True)
    
    # Create log file if it doesn't exist
    if not os.path.exists(LOG_FILE):
        with open(LOG_FILE, 'w') as f:
            f.write(f"[INFO] AlgoGT Console started at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    
    with open(LOG_FILE, 'r') as f:
        # Read existing lines first
        lines = f.readlines()
        for line in lines[-100:]:  # Show last 100 lines on connect
            yield f"data: {line.rstrip()}\n\n"
        
        # Then follow new lines
        while True:
            line = f.readline()
            if line:
                yield f"data: {line.rstrip()}\n\n"
            else:
                time.sleep(0.1)  # Wait for new data

@app.route('/')
def index():
    """Serve the console viewer."""
    return render_template_string(CONSOLE_HTML)

@app.route('/stream')
def stream():
    """Server-Sent Events endpoint for log streaming."""
    return Response(tail_log_file(), mimetype='text/event-stream')

if __name__ == '__main__':
    print("=" * 60)
    print("  AlgoGT Web Console")
    print("  URL: http://127.0.0.1:5051")
    print("=" * 60)
    app.run(host='127.0.0.1', port=5051, debug=False, threaded=True)
