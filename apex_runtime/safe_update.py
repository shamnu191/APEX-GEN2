"""0158 controlled LOCAL update: backup both databases, then reviewed migrations.

Never imports business apps into this coordinator. Each existing database CLI
invocation gets a separate process so Healthcare/Life historical import aliases
cannot mix. No reset, stamp, downgrade, automatic restore or remote option.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
WORKSPACES = ('healthcare', 'life')
QUERY_ENV = {
    'sslmode':'PGSSLMODE', 'sslcert':'PGSSLCERT', 'sslkey':'PGSSLKEY',
    'sslrootcert':'PGSSLROOTCERT', 'sslcrl':'PGSSLCRL', 'sslcrldir':'PGSSLCRLDIR',
    'channel_binding':'PGCHANNELBINDING', 'gssencmode':'PGGSSENCMODE',
    'connect_timeout':'PGCONNECT_TIMEOUT', 'application_name':'PGAPPNAME',
    'options':'PGOPTIONS', 'sslpassword':'PGSSLPASSWORD',
}


class UpdateStopped(RuntimeError):
    """A safe, credential-free diagnostic that is suitable for console output."""


def canonical_digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def run_cli(workspace: str, command: str, *args: str) -> dict:
    result = subprocess.run([sys.executable, str(ROOT/'tools/database.py'), workspace, command, *map(str,args)],
        cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3600)
    if result.returncode:
        # Driver messages can contain connection arguments. Do not repeat them.
        raise UpdateStopped(f'{workspace}: {command} did not pass (exit {result.returncode}). '
            f'Run tools\\database.py {workspace} status for its sanitized diagnostic. No automatic repair was attempted.')
    try:
        data = json.loads(result.stdout)
        if not isinstance(data, dict): raise ValueError()
        return data
    except (ValueError, TypeError):
        raise UpdateStopped(f'{workspace}: database check did not return a valid review. No migration will be guessed.') from None


def validate_review(workspace: str, report: dict, url) -> None:
    if report.get('workspace') != workspace or report.get('database') != url.database:
        raise UpdateStopped(f'{workspace}: database name/workspace did not match the configured target.')
    identity = report.get('identity') or {}
    if identity.get('workspace') != workspace or not identity.get('instance_id'):
        raise UpdateStopped(f'{workspace}: an existing verified database identity is required. Use the separate initial provisioning procedure.')
    try:
        address = ipaddress.ip_address(str(report.get('server_address','')).split('/')[0])
    except ValueError:
        raise UpdateStopped(f'{workspace}: the server did not identify a local loopback address.') from None
    if not address.is_loopback:
        raise UpdateStopped(f'{workspace}: remote database detected. This updater is local-only; keep the separate deployment migration job.')
    if report.get('server_port') != (url.port or 5432):
        raise UpdateStopped(f'{workspace}: the checked server port differs from the configured target.')
    if report.get('source_integrity') != 'verified' or len(report.get('source_heads',[])) != 1:
        raise UpdateStopped(f'{workspace}: migration source integrity/lineage was not verified.')
    if report.get('missing_columns') or report.get('schema_problems'):
        raise UpdateStopped(f'{workspace}: existing schema incompatibility detected. No stamp, reset or skipped migration is allowed.')
    if not report.get('pending') and not report.get('schema_ready'):
        raise UpdateStopped(f'{workspace}: no pending migration can resolve the reported compatibility state.')


def backup_environment(url, username: str) -> dict:
    # Explicit URL target, not an unrelated PGHOST/PGSERVICE inherited by a PC.
    env = {key:value for key,value in os.environ.items() if not key.upper().startswith('PG')}
    env.update(PGHOST=url.host, PGPORT=str(url.port or 5432), PGDATABASE=url.database,
               PGUSER=url.username or username, PGCONNECT_TIMEOUT='15', PGAPPNAME='apex_safe_local_backup')
    if url.password is not None: env['PGPASSWORD'] = url.password
    for key,value in url.query.items():
        if key not in QUERY_ENV or not isinstance(value, str):
            raise UpdateStopped('A database URL contains a backup connection option that this updater cannot safely reproduce.')
        env[QUERY_ENV[key]] = value
    # Always bound connection establishment, even if a URL requested infinity.
    try: env['PGCONNECT_TIMEOUT'] = str(max(1, min(30, int(env['PGCONNECT_TIMEOUT']))))
    except ValueError: raise UpdateStopped('The configured PostgreSQL connection timeout is invalid.') from None
    return env


def pg_tools(selected: str | None) -> tuple[Path,Path,str]:
    candidates = []
    explicit = selected or os.getenv('APEX_PG_BIN')
    if explicit:
        candidates.append(Path(explicit))
    else:
        found = shutil.which('pg_dump')
        if found: candidates.append(Path(found).resolve().parent)
        if os.name == 'nt':
            for root in [os.getenv('ProgramFiles',r'C:\Program Files'),os.getenv('ProgramFiles(x86)',r'C:\Program Files (x86)')]:
                base = Path(root)/'PostgreSQL'
                if base.exists():
                    candidates.extend(p/'bin' for p in sorted(base.iterdir(), key=lambda p:[int(n) for n in re.findall(r'\d+',p.name)] or [0], reverse=True))
    suffix = '.exe' if os.name == 'nt' else ''
    for directory in candidates:
        dump,restore = directory/('pg_dump'+suffix),directory/('pg_restore'+suffix)
        if not (dump.is_file() and restore.is_file()): continue
        versions=[]
        for binary in (dump,restore):
            result=subprocess.run([str(binary),'--version'],capture_output=True,text=True,timeout=15)
            match=re.search(r'\(PostgreSQL\)\s+(\d+(?:\.\d+)*)',result.stdout)
            if result.returncode or not match: break
            versions.append(match.group(1))
        if len(versions)==2 and versions[0].split('.')[0]==versions[1].split('.')[0]:
            return dump,restore,versions[0]
    raise UpdateStopped('Matching pg_dump and pg_restore were not found. Install PostgreSQL client tools, '
                        'or pass --pg-bin "C:\\Program Files\\PostgreSQL\\18\\bin". No migrations were applied.')


def backup_root(value: str | None) -> Path:
    if value: path=Path(value).expanduser().resolve()
    else:
        desktop=Path.home()/'Desktop'
        if os.name=='nt':
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
                    desktop=Path(os.path.expandvars(winreg.QueryValueEx(key,'Desktop')[0]))
            except (OSError,ImportError): pass
        path=(desktop/'APEX_DB_BACKUPS').resolve()
    if path==ROOT or ROOT in path.parents:
        raise UpdateStopped('Backups must be outside the application/Git source folder.')
    path.mkdir(parents=True,exist_ok=True)
    directory=path/(datetime.now().strftime('APEX_UPDATE_%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:8])
    directory.mkdir(mode=0o700)
    return directory


def make_backup(workspace: str, url, report: dict, directory: Path, tools: tuple) -> dict:
    dump,restore,version=tools
    target=directory/(workspace+'.dump')
    temporary=directory/(workspace+'.dump.partial')
    env=backup_environment(url, report['username'])
    # Create privately, exclusively; pg_dump receives no password in its arguments.
    with temporary.open('xb'): pass
    if os.name != 'nt': temporary.chmod(0o600)
    try:
        commands=[
            [str(dump),'--no-password','--format=custom','--file',str(temporary)],
            [str(restore),'--list',str(temporary)],
            # Read/decompress the entire archive into a null SQL output file.
            # No --dbname / connection is supplied, so this cannot restore data.
            [str(restore),'--file',os.devnull,str(temporary)],
        ]
        for index,command in enumerate(commands):
            result=subprocess.run(command,env=env,cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=3600)
            if result.returncode:
                label='backup' if index==0 else 'archive verification'
                raise UpdateStopped(f'{workspace}: {label} failed. Check client/server compatibility, connection and disk space. No migration was started.')
        with temporary.open('rb') as archive:
            signature = archive.read(5)
        if temporary.stat().st_size < 32 or signature != b'PGDMP':
            raise UpdateStopped(f'{workspace}: backup is not a complete custom-format archive.')
        temporary.replace(target)
        return {'workspace':workspace,'database':report['database'],'instance_id':report['identity']['instance_id'],
                'path':str(target),'bytes':target.stat().st_size,'sha256':file_digest(target),
                'client_version':version,'verification':'TOC and complete archive-to-SQL read; not a restored-database rehearsal'}
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def verify_backups(backups: list[dict]) -> None:
    if {b['workspace'] for b in backups} != set(WORKSPACES) or len(backups)!=2:
        raise UpdateStopped('Both workspace backups must exist before any migration.')
    for row in backups:
        path=Path(row['path'])
        if not path.is_file() or path.stat().st_size!=row['bytes'] or file_digest(path)!=row['sha256']:
            raise UpdateStopped('A backup changed or disappeared. No migration is authorized.')


def write_manifest(path: Path, manifest: dict) -> None:
    temporary=path.with_suffix('.tmp')
    with temporary.open('w',encoding='utf-8') as stream:
        json.dump(manifest,stream,indent=2);stream.flush();os.fsync(stream.fileno())
    temporary.replace(path)
    if os.name!='nt': path.chmod(0o600)


def execute(args, urls: dict) -> int:
    original={name:run_cli(name,'status') for name in WORKSPACES}
    for name in WORKSPACES:
        validate_review(name,original[name],urls[name])
        result=original[name]
        print(f"[{name}] {result['database']} | current: {', '.join(result['revisions'])} | pending: {', '.join(result['pending']) or 'none'}")
    if original['healthcare']['identity']['instance_id']==original['life']['identity']['instance_id']:
        raise UpdateStopped('Healthcare and Life reported the same database instance identity.')
    pending=[name for name in WORKSPACES if original[name]['pending']]
    if args.check_only:
        print('Read-only check finished. No backup, migration or startup was performed.')
        return 3 if pending else 0
    if pending:
        print('\nClose every local APEX process and stop other writers before proceeding.')
        print('Both existing databases will be backed up outside the application folder. No records are reset.')
        tools=pg_tools(args.pg_bin)
        directory=backup_root(args.backup_dir)
        manifest={'release':'0158','started_utc':datetime.now(timezone.utc).isoformat(),
                  'state':'backup_in_progress','backups':[],'applied':[]}
        manifest_path=directory/'UPDATE_MANIFEST.json'
        write_manifest(manifest_path,manifest)
        try:
            for name in WORKSPACES:
                print(f'[{name}] Creating and reading back its complete backup... ',flush=True)
                manifest['backups'].append(make_backup(name,urls[name],original[name],directory,tools))
                write_manifest(manifest_path,manifest)
            verify_backups(manifest['backups'])
            reviews={}
            for name in WORKSPACES:
                path=directory/(name+'-review.json')
                review=run_cli(name,'preview','--file',str(path))
                if review.get('review')!=original[name] or review.get('sha256')!=canonical_digest(original[name]):
                    raise UpdateStopped(f'{name}: database/schema/source changed during backup. Run a fresh update; no migration was applied.')
                reviews[name]=(path,review['sha256'])
            manifest['state']='awaiting_confirmation';write_manifest(manifest_path,manifest)
            print(f'\nVerified backup files: {directory}')
            print('Apply only these pending changes:')
            for name in pending:print(f"  {name} / {original[name]['database']}: {', '.join(original[name]['pending'])}")
            if input('With local ERP processes stopped, type UPDATE to apply, or press Enter to cancel: ').strip()!='UPDATE':
                manifest['state']='cancelled';write_manifest(manifest_path,manifest)
                print('Cancelled. Backups retained; no migrations applied.');return 2
            verify_backups(manifest['backups'])
            # Validate BOTH unchanged targets once again before the first write.
            for name in WORKSPACES:
                if run_cli(name,'status')!=original[name]:
                    raise UpdateStopped(f'{name}: reviewed database/source changed. Start a fresh reviewed update.')
            for name in pending:
                path,confirmation=reviews[name]
                manifest['state']='applying_'+name;write_manifest(manifest_path,manifest)
                final=run_cli(name,'apply','--file',str(path),'--confirm',confirmation,
                              '--expected-database',original[name]['database'])
                if not final.get('schema_ready'):raise UpdateStopped(f'{name}: post-migration schema verification failed.')
                manifest['applied'].append(name);write_manifest(manifest_path,manifest)
            manifest['state']='verifying';write_manifest(manifest_path,manifest)
        except BaseException:
            manifest['state']='stopped';write_manifest(manifest_path,manifest)
            print(f'Update stopped. Backups and review records: {directory}')
            print('No automatic restore or rollback was attempted. Inspect both revisions before retrying.')
            raise
    else:
        manifest_path=None
        print('Both databases are current. No migration or backup is needed.')
    for name in WORKSPACES:
        final=run_cli(name,'verify')
        validate_review(name,final,urls[name])
        if not final.get('schema_ready'):raise UpdateStopped(f'{name}: final verification failed. ERP was not started.')
    if manifest_path:
        manifest['state']='verified';write_manifest(manifest_path,manifest)
    print('Both databases verified.')
    if args.no_start:return 0
    print('Starting APEX GEN2...')
    return subprocess.run([sys.executable,str(ROOT/'launch_apex.py'),'--port',str(args.port)],cwd=ROOT).returncode


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description='Local-only, backup-first APEX update and safe startup.')
    parser.add_argument('--check-only',action='store_true',help='Read-only status; do not back up, migrate or start.')
    parser.add_argument('--no-start',action='store_true',help='Finish after verified updates.')
    parser.add_argument('--backup-dir',help='Backup destination outside the source folder (default: Desktop/APEX_DB_BACKUPS).')
    parser.add_argument('--pg-bin',help='Directory containing matching pg_dump and pg_restore binaries.')
    parser.add_argument('--port',type=int,default=5000)
    args=parser.parse_args(argv)
    try:
        if not 1<=args.port<=65535:raise UpdateStopped('Choose a valid local port (1 to 65535).')
        from dotenv import load_dotenv
        from .configuration import database_url,validate_targets
        load_dotenv(ROOT/'.env',override=False)
        if os.getenv('APEX_ENV','').strip().lower()=='production':
            raise UpdateStopped('This updater does not run in production. Keep the existing DigitalOcean migration job.')
        validate_targets()
        urls={name:database_url(name) for name in WORKSPACES}
        for name,url in urls.items():
            if url.host.lower() not in {'localhost','127.0.0.1','::1'}:
                raise UpdateStopped(f'{name}: remote connections are refused by this LOCAL updater.')
            backup_environment(url,url.username or '') # reject unsupported options before any backup/write
        return execute(args,urls)
    except UpdateStopped as exc:print('STOP:',exc);return 1
    except (EOFError,KeyboardInterrupt):print('\nSTOP: Update cancelled. No automatic rollback or restore.');return 2
    except subprocess.TimeoutExpired:print('STOP: A database or backup operation timed out. Inspect revisions before retrying.');return 1
    except Exception as exc:
        # Never print arbitrary exceptions that may contain passwords or SQL rows.
        print(f'STOP: Update could not finish ({type(exc).__name__}). No automatic reset, stamp or restore was attempted.');return 1


if __name__=='__main__':raise SystemExit(main())
