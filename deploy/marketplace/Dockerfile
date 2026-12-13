FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt 'gunicorn==27.0.1' && useradd --uid 10001 --create-home april && mkdir /data && chown april:april /data
# Share the same package validator, provider IDs and offline templates as the Mac client.
COPY *.py /app/
COPY services/tri_triag/*.py /app/services/tri_triag/
COPY services/__init__.py /app/services/__init__.py
COPY april_common/*.py /app/april_common/
COPY deploy/marketplace/service.py deploy/marketplace/ui.js deploy/marketplace/ui.css deploy/marketplace/index.html /app/deploy/marketplace/
USER april
ENV APRIL_CATALOG_DB=/data/marketplace.sqlite3
EXPOSE 8771
CMD ["gunicorn","--bind","0.0.0.0:8771","--workers","2","--no-control-socket","--limit-request-field_size","4096","deploy.marketplace.service:application"]
