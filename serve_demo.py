"""
Serve the TokenScout browser demo locally (no login, sample data only).

    python3 serve_demo.py            # http://127.0.0.1:8765
    python3 serve_demo.py --port 9000
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the TokenScout demo")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    demo_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=demo_dir)
    with http.server.HTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"TokenScout demo (simulated sample data): http://127.0.0.1:{args.port}")
        print("Ctrl+C to stop.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
