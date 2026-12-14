FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home april && mkdir /data && chown april:april /data
# Explicit source-only copies keep local profiles, credentials, Git history,
# build products and untracked workspace files outside the image.
COPY *.py /app/
COPY deploy/remote-worker/preview.js deploy/remote-worker/office.html deploy/remote-worker/office.js deploy/remote-worker/excel.js deploy/remote-worker/phone.html deploy/remote-worker/style.css deploy/remote-worker/app.js /app/deploy/remote-worker/
COPY services/tri_triag/*.py /app/services/tri_triag/
COPY services/__init__.py /app/services/__init__.py
COPY april_common/*.py /app/april_common/
USER april
ENV APRIL_DEPENDENCY_CACHE=/data/verified-npm
ENV APRIL_REMOTE_DB=/data/jobs.sqlite3
EXPOSE 8769
CMD ["python", "remote_worker.py", "--host", "0.0.0.0"]
