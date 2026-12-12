"""Compatibility command names for the reviewed, combined-application tooling."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['status','pair-plan','pair-apply','deliver'])
    p.add_argument('--file'); p.add_argument('--confirm')
    p.add_argument('--admin-id'); p.add_argument('--reason')
    p.add_argument('--approve-conflicts', action='store_true')
    p.add_argument('--limit', type=int, default=50)
    args = p.parse_args()
    if args.command == 'deliver':
        from tools.deliver_intercompany import main as run
        sys.argv = [sys.argv[0], 'healthcare', '--limit', str(args.limit)]
    else:
        from tools.pairing import main as run
        command = {'status':'status','pair-plan':'plan','pair-apply':'apply'}[args.command]
        sys.argv = [sys.argv[0], command]
        for key in ('file','confirm','admin_id','reason'):
            value = getattr(args, key)
            if value is not None:
                sys.argv.extend(['--' + key.replace('_','-'), value])
        if args.approve_conflicts:
            sys.argv.append('--approve-conflicts')
    return run()


if __name__ == '__main__':
    raise SystemExit(main())
