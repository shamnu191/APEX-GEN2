"""Fail-closed package policy and private, non-deploying App Spec merge."""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml
from jsonschema import Draft4Validator

HERE = Path(__file__).resolve().parent
CONFIG = HERE / 'app.yaml'
SCHEMA = HERE / 'app_spec.schema.json'
DIGEST = '9ae6151780a75ae35e447fd53b26a78068247eb267016496da0e4fd85e8f50a8'
CONTRACT = '90f4fc5ebf011476bf8ff050cf2d42b87f481447d4cc20330524c8ac88bcba1f'


class Unique(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError('Duplicate or ambiguous App Spec keys.')
        return result


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    try:
        return yaml.load(path.read_bytes(), Loader=Unique)
    except Exception:
        raise ValueError('Missing or ambiguous YAML. Use an original exported App Spec.') from None


def validate(spec):
    schema = json.loads(SCHEMA.read_bytes())
    error = next(Draft4Validator(schema).iter_errors(spec), None)
    if error:
        raise ValueError('App Spec schema mismatch at ' + '/'.join(map(str,error.absolute_path)))


def validate_package():
    for file, digest in ((CONFIG,DIGEST),(SCHEMA,CONTRACT)):
        require(file.is_file() and hashlib.sha256(file.read_bytes().replace(b'\r\n',b'\n')).hexdigest()==digest,
                'Missing or unreviewed DigitalOcean policy or App Spec schema.')
    spec = read(CONFIG)
    validate(spec)
    web,job=spec['services'][0],spec['jobs'][0]
    require(job['kind']=='PRE_DEPLOY' and job['run_command']=='python -m deploy.predeploy_gate --migrate --require-pairing'
            and web['run_command']=='gunicorn --config gunicorn.conf.py run:asgi'
            and web['health_check']['http_path']=='/readyz' and web['liveness_health_check']['http_path']=='/healthz'
            and web['termination']=={'drain_seconds':60,'grace_period_seconds':180}
            and env(web)['APEX_AUTO_MIGRATE']['value']=='false' and env(job)['APEX_AUTO_MIGRATE']['value']=='true',
            'Inconsistent Stage 2 service or job.')
    for path, fragments in {
        '.gitattributes': ('*.py text eol=lf','*.json text eol=lf','*.sql text eol=lf','*.txt text eol=lf','*.ttf binary','*.xlsx binary'),
        'Dockerfile': ('python -m deploy.predeploy_gate --source-only','"run:asgi"','EXPOSE 8080'),
        'Procfile': ('web: '+spec['services'][0]['run_command'],),
        'gunicorn.conf.py': ('apex_runtime.gunicorn_worker.DrainingWorker','135, 120, 150','--require-pairing'),
        'run.py': ('ASGI(app)','databases_ready'),
        'requirements.txt': ('gunicorn==26.0.0','PyYAML==','jsonschema=='),
    }.items():
        content = (HERE.parent/path).read_text()
        require(all(v in content for v in fragments), 'Inconsistent DigitalOcean package file '+path)
    return spec


def component(spec, group, name):
    found = [item for item in spec.get(group,[]) if item.get('name')==name]
    require(len(found)==1,'Select exactly one existing '+group+' component.')
    return found[0]


def env(component):
    entries = component.get('envs',[])
    result = {e['key']:e for e in entries}
    require(len(entries)==len(result),'Duplicate environment variable.')
    return result


def check_onedrive(common, web):
    """Validate only private exported configuration. Never print or copy a value."""
    prefix = 'APEX_ONEDRIVE_'
    fields = {}
    for source in (common, web):
        for key, entry in source.items():
            if not key.startswith(prefix):
                continue
            name = key[len(prefix):]
            require(name not in fields, 'Remove a shadowed OneDrive binding before merging.')
            require(entry.get('scope')=='RUN_TIME' and entry.get('value'),
                    'Check the OneDrive RUN_TIME binding for '+name)
            if name in ('CERT_PFX_B64','CERT_PFX_PASSWORD','PRIVATE_KEY','CLIENT_SECRET'):
                require(entry.get('type')=='SECRET' and entry['value'].startswith(('EV[','$'+'{')),
                        'Use an encrypted OneDrive runtime secret for '+name)
            fields[name] = entry['value']
    if not fields or fields=={'ENABLED':'false'}:
        return
    require(all(k in fields for k in ('ENABLED','TENANT_ID','CLIENT_ID','DRIVE_ID','ROOT_FOLDER_ID')),
            'Check the OneDrive runtime identifiers.')
    require(fields['ENABLED'].lower() in ('true','false'),'Check the OneDrive runtime switch.')
    pfx = 'CERT_PFX_B64' in fields
    temporary = 'CLIENT_SECRET' in fields
    require(pfx==('CERT_PFX_PASSWORD' in fields)
            and sum((pfx,'PRIVATE_KEY' in fields,temporary))==1
            and ('CERT_THUMBPRINT' in fields)!=temporary,
            'Configure exactly one complete OneDrive authentication method.')
    require(not temporary or fields['ENABLED'].lower()=='false' and
            fields.get('ALLOW_TEST_SECRET')=='true','Temporary secrets require explicit disabled testing.')


def merge(spec, policy, service_name, job_name):
    validate(spec)
    original = deepcopy(spec)
    service = component(spec,'services',service_name)
    job = component(spec,'jobs',job_name)
    require(job.get('kind')=='PRE_DEPLOY','Choose the existing PRE_DEPLOY job.')
    def source(c):
        for key in ('github','git','gitlab','bitbucket'):
            if key in c:
                return key, {k:v for k,v in c[key].items() if k!='deploy_on_push'}, c.get('source_dir','/').rstrip('/')
    require(source(service) and source(service)==source(job),'Service and job must share the same reviewed source.')
    require(service.get('protocol','HTTP')=='HTTP','Use HTTP ingress to Gunicorn.')
    common = env(spec)
    check_onedrive(common, env(service))
    require(common.get('APEX_AUTO_MIGRATE',{}).get('value','false').lower() in ('false','0','no','off'),
            'Remove app-wide auto-migration. Only the release job may enable it.')
    for group, target in [('services', service),('jobs', job)]:
        source_policy = policy[group][0]
        for key in ('dockerfile_path','run_command','http_port','health_check','liveness_health_check','termination'):
            if key in source_policy:
                target[key] = deepcopy(source_policy[key])
        current = env(target)
        settings = {k:v['value'] for k,v in env(source_policy).items()}
        for k,v in settings.items():
            require(all(d.get(k,{}).get('type')!='SECRET' for d in (common,current)),
                    'Deployment control conflicts with an encrypted variable.')
            if k in current:
                current[k].update(value=v,scope='RUN_TIME')
            else:
                target.setdefault('envs',[]).append(dict(key=k,value=v,scope='RUN_TIME'))
        effective = {**common,**env(target)}
        require(effective.get('PORT',{}).get('value','8080')=='8080','Review existing PORT before merge.')
        for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL','INTERCOMPANY_SIGNING_KEY','SECRET_KEY',
                    'HEALTHCARE_EXPECTED_DATABASE','LIFE_EXPECTED_DATABASE','APP_BASE_URL'):
            entry = effective.get(key,{})
            value = entry.get('value') or ''
            require(value and entry.get('scope')!='BUILD_TIME','Required runtime binding missing for '+key)
            if key.endswith(('_KEY','DATABASE_URL')):
                require(value.startswith(('EV[','$'+'{')),'Use encrypted or managed runtime bindings for '+key)
        for key,entry in effective.items():
            if entry.get('type')=='SECRET':
                require((entry.get('value') or '').startswith(('EV[','$'+'{')),'Missing encrypted secret. Export using doctl.')
    # Only the two named components may differ. All location, routing, scale
    # and source properties and unrelated environment records stay untouched.
    for group,name in [('jobs',job_name),('services',service_name)]:
        old,new = (component(s,group,name) for s in (original,spec))
        for key in ('run_command','dockerfile_path','health_check','liveness_health_check','termination','http_port','envs'):
            if key in new:
                old[key] = new[key]
    require(original==spec,'Unexpected App Spec changes.')
    validate(spec)
    return spec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['check','merge'])
    parser.add_argument('--live',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--service')
    parser.add_argument('--job')
    args = parser.parse_args()
    doc = validate_package()
    if args.mode=='merge':
        require(all((args.live,args.output,args.service,args.job)),'Supply --live --output --service --job.')
        require(not args.output.resolve().is_relative_to(HERE.parent),'Store private specs outside the application directory.')
        doc = merge(read(args.live),doc,args.service,args.job)
    data = yaml.safe_dump(doc,sort_keys=False).encode()
    process = subprocess.run(['doctl','apps','spec','validate','--schema-only','-'],
                             input=data,capture_output=True,timeout=30)
    require(process.returncode==0,'doctl rejected this App Spec. No output was written.')
    if args.mode=='merge':
        with os.fdopen(os.open(args.output,os.O_WRONLY | os.O_CREAT | os.O_EXCL,0o600),'wb') as output:
            output.write(data)
    print('App Spec schema verified. No deployment performed.')


if __name__=='__main__':
    try:
        main()
    except ValueError as e:
        print('STOP:',str(e),file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print('STOP: App Spec validation failed. Check inputs and doctl installation.',type(e).__name__,file=sys.stderr)
        sys.exit(2)
