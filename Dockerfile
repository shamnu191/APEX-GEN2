FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PORT=8080 APEX_ENV=production HEALTHCARE_MIGRATION_PROFILE=cloud
RUN python -m deploy.predeploy_gate --source-only
EXPOSE 8080
CMD ["gunicorn", "--config", "gunicorn.conf.py", "run:asgi"]
