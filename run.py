"""Entry point: python run.py [--host 127.0.0.1] [--port 8000]"""
import argparse
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description="QazTwin Lite server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)  # works no matter which folder it is started from
    sys.path.insert(0, str(ROOT))
    print(f"QazTwin Lite: http://{args.host}:{args.port}   webhook: http://{args.host}:{args.port}/webhook")
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
