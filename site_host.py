"""Generate a self-contained static host from a reviewed site release."""
import re

from chat import ChatError


def configuration(host, access):
    if not isinstance(host,str) or len(host)>253 or access not in ("restricted","public"):
        raise ChatError("Choose a domain and access mode.")
    host=host.lower().strip()
    if (not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host)
            or host.endswith((".local",".internal",".localhost",".invalid"))):
        raise ChatError("Use a DNS name such as demo.example.org, without a scheme, port or path.")
    restricted=access=="restricted"
    auth="    basic_auth {\n        viewer {env.SITE_PASSWORD_HASH}\n    }\n" if restricted else ""
    env=('    environment:\n      SITE_PASSWORD_HASH: "${SITE_PASSWORD_HASH:?Set a bcrypt hash before starting}"\n'
         if restricted else "")
    server=(host+" {\n"+auth+"    root * /srv\n    encode gzip\n    header X-Content-Type-Options nosniff\n"
            "    header Referrer-Policy no-referrer\n    file_server\n}\n")
    compose=("services:\n  site:\n    image: caddy:2-alpine\n    restart: unless-stopped\n"+env+
             '    ports:\n      - "80:80"\n      - "443:443"\n'
             '    volumes:\n      - ./site:/srv:ro\n      - ./Caddyfile:/etc/caddy/Caddyfile:ro\n'
             '      - certificates:/data\n      - config:/config\nvolumes:\n  certificates:\n  config:\n')
    instructions=("## Self-hosting the captured site\n\nTarget https://"+host+" · "+access+" access.\n\n"
        "Inspect the files before publishing. Use a separate domain from any private app or administration service. "
        "Point DNS at your Docker host and allow ports 80 and 443 for this site. "
        "This configuration serves only the site directory. It does not execute a server backend.\n\n")
    if restricted:
        instructions+=("Generate a password hash interactively with `docker run --rm -it caddy:2-alpine caddy hash-password`. "
            "Set SITE_PASSWORD_HASH to that bcrypt hash on the host using single quotes. The login name is viewer. "
            "Keep the password and hash outside the site folder.\n\n")
    instructions+=("From the unpacked directory run `docker compose up -d`. Verify the HTTPS page and access settings. "
                   "Run `docker compose down` to stop serving it. Keep certificate volumes across updates.\n")
    return {"Caddyfile":server,"compose.yaml":compose,"HOSTING.md":instructions}
