"""One local process, one virtual environment, two explicitly checked databases."""
import argparse,os,subprocess,sys,venv
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def main():
    p=argparse.ArgumentParser(description='APEX GEN2 single-application local launcher')
    p.add_argument('--setup',action='store_true');p.add_argument('--check',action='store_true')
    p.add_argument('--port',type=int,default=5000)
    a=p.parse_args();os.chdir(ROOT)
    py=ROOT/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if a.setup:
        if not py.exists():venv.create(ROOT/'.venv',with_pip=True)
        result=subprocess.run([str(py),'-m','pip','install','-r',str(ROOT/'requirements.txt')])
        if result.returncode:return result.returncode
        print('Environment setup finished. Keep the existing root .env beside RUN_APEX.bat; follow START_HERE.md.')
        print('No database was created, migrated, copied or reset.')
        return 0
    if not py.exists():print('Run SETUP_APEX.bat first.');return 1
    if Path(sys.prefix).resolve()!=(ROOT/'.venv').resolve():
        return subprocess.run([str(py),str(__file__),*sys.argv[1:]]).returncode
    from apex_runtime.application import create_application
    from apex_runtime.database import status
    try:application=create_application()
    except Exception as exc:
        print('STOP: application configuration is incomplete:',str(exc));return 1
    failures=[]
    for workspace,app in application.applications.items():
        try:
            result=status(workspace,app)
            print(f"[{workspace}] {result['database']} | database: {', '.join(result['revisions']) or 'empty'} | source: {', '.join(result['source_heads'])}")
            if not result['schema_ready']:
                failures.append(workspace);print('Pending/incompatible schema. For a local update run APEX_UPDATE.bat (backup and confirmation required). See START_HERE.md.')
            elif workspace=='life' and not result['factory_cutover_verified']:
                print('[life] Factory cutover is not verified. Life business pages stay blocked until the reviewed transition is completed.')
        except Exception as exc:
            failures.append(workspace)
            print(f'[{workspace}] Read-only database check failed ({type(exc).__name__}). Check its configuration and PostgreSQL availability; no fallback is used.')
    if a.check:return 3 if failures else 0
    if 'healthcare' in failures:return 3
    if 'life' in failures:print('Healthcare remains available; Life will show a recoverable database/schema error.')
    print(f'APEX GEN2: http://127.0.0.1:{a.port} — keep this window open. Ctrl+C stops the local server.')
    from apex_runtime.healthcare_maintenance import start
    from apex_runtime.background import start_services
    start_services(application)
    start(application)
    from werkzeug.serving import run_simple
    run_simple('127.0.0.1',a.port,application,threaded=True,use_reloader=False,use_debugger=False)
    return 0
if __name__=='__main__':raise SystemExit(main())
