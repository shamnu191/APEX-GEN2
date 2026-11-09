#!/usr/bin/env python3
"""Retired worker entrypoint; intentionally performs no database or queue work."""
import sys


def main(argv=None):
    print('Order Tracking imports are request-driven in 0101. This import-worker '
          'command is retired; run only the normal ERP web service.', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
