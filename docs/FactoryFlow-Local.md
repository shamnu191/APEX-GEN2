# Optional local Docker Compose pilot

> This document records its original build. For current instructions and verification, see [0319 release notes](RELEASE_0319.md) and [Factory operations](FactoryFlow.md). Older Raw Lots and routine raw inspection instructions are superseded.

Use a clean copy of this ZIP with Docker Compose v2, Python 3 and access to pull/build the images. The optional local compose file uses two isolated PostgreSQL 16 services, private volumes, a one-shot migration job and one APEX web container. Only the web port binds to loopback. The official PostgreSQL development image initializes its own database owner. Keep these credentials and development settings separate from production.

In the extracted root, generate disposable secrets once. The command uses exclusive file creation to preserve any earlier values.

```shell
python -c "import secrets,os; f=os.fdopen(os.open('.env.factory-local',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w'); f.writelines('APEX_LOCAL_'+n+'='+secrets.token_hex(32)+chr(10) for n in ('HC_DB','SL_DB','SESSION','SIGNING')); f.close()"
docker compose --env-file .env.factory-local -f compose.local.yaml up --build -d
docker compose --env-file .env.factory-local -f compose.local.yaml ps -a
docker compose --env-file .env.factory-local -f compose.local.yaml exec web python -m tools.healthcare_cli create-admin
docker compose --env-file .env.factory-local -f compose.local.yaml exec web python -m tools.pairing status
```

Confirm the migration job exited successfully. A fresh local pair initially has no peer records. Obtain the permanent administrator ID and follow the reviewed pairing procedure in `docs/PAIRING_REPAIR_0305.md`. Prefix Python commands with `docker compose --env-file .env.factory-local -f compose.local.yaml exec web` and keep the signed review file under `/app/instance` until review is complete. After pairing, complete the [reviewed first Factory transition](FactoryFlow.md) when required. Use /app/instance for the review file, stop ordinary order traffic and pass --allow-remote for the approved write to the isolated Compose service hosts. Verify the strict deployment check and use the local site at `http://127.0.0.1:5000`. Never connect real credentials or live mail providers for a pilot.

To stop while preserving the two databases and local files, run `docker compose --env-file .env.factory-local -f compose.local.yaml down`. Keep the same private environment file with the pilot. For a fresh pilot, choose a different project name with the Compose `-p` option and generate a different environment file. Stop the first project before reusing port 5000.

Only YAML structure was checked for this optional profile. Docker startup was not executed in the verification environment.
