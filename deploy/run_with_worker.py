#!/usr/bin/env python3
"""0101 compatibility entrypoint for previously configured Run Commands.

Despite the retained filename this starts WEB ONLY. The old import worker is
retired. New deployment configurations should use python deploy/run_web.py.
"""
from run_web import main

if __name__ == '__main__':
    raise SystemExit(main())
