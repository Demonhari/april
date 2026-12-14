FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir 'gunicorn==27.0.1' && useradd --uid 10001 --create-home april && mkdir /data && chown april:april /data
COPY deploy/sharing/team.py deploy/sharing/members.py deploy/sharing/live.py deploy/sharing/service.py deploy/sharing/index.html deploy/sharing/ui.js deploy/sharing/ui.css /srv/
USER april
ENV APRIL_SHARE_DB=/data/shared.sqlite3
EXPOSE 8770
CMD ["gunicorn","--bind","0.0.0.0:8770","--workers","2","--no-control-socket","--limit-request-field_size","4096","service:application"]
