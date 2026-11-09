"""Compatibility command: one combined web process, with no retired import worker."""
try:
    from .run_web import main
except ImportError:
    from run_web import main

if __name__ == "__main__":
    main()
