"""Entry point for the standard local safe updater."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from apex_runtime.safe_update import main
if __name__=='__main__':raise SystemExit(main())
