"""Generate a self-contained static host from a reviewed site release."""
import re
from pathlib import Path

from chat import ChatError


def configuration(host, access, backend=False):
    if type(backend) is not bool:
        raise ChatError("Choose static or application hosting.")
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
    instructions+="""
## Managed releases and rollback

Keep the original hosting directory private and use it for every deployment.
Only the static site changes. The hosting configuration and accounts stay in place.
Use Python 3.11 or later on Linux. Inspect the whole export before staging.

1. Run python3 releases.py stage . in the original hosting directory.
2. Compare the staged digest with the reviewed build digest in APRIL.
3. Run python3 releases.py use DIGEST --current none and confirm the switch.
4. Start the managed configuration with docker compose -f compose.yaml -f compose.releases.yaml up -d --build.
5. Check https://your-domain/april-release.txt against the selected digest. Existing access rules still apply.

For later deployments unpack new exports outside this directory and run python3 releases.py stage /path/to/export.
Use python3 releases.py status to list releases. To deploy or roll back, run
python3 releases.py use TARGET_DIGEST --current ACTIVE_DIGEST. The site changes
as one operation. Keep the staged directories private and unchanged. The status
command reports the selected files on disk. Check HTTPS separately after switching.
"""
    instructions+="""
## Publish and roll back inside APRIL

Use this optional configuration instead of the manual release directory.
Set DNS for the site and publish."""+host+""". Generate an independent random
publisher key on the server with the following command. Keep the first line in
a password manager. Set RELEASE_KEY_HASH to the second line. Never reuse a member key.

    python3 -c 'import secrets,hashlib; k=secrets.token_urlsafe(32); print(k,hashlib.sha256(k.encode()).hexdigest())'
    docker compose -f compose.yaml -f compose.publish.yaml up -d --build

In Website build and publication, enter the same domain and use Read versions,
then Review live publication. The site is empty until the first approved upload.
Keep the releases volume backed up. Up to 32 distinct builds are retained.
Switching a version only changes static content. The gateway never runs uploaded
code. Keep its dedicated host and credential separate from the site and member logins.
"""
    instructions += """
For guided publisher setup on a new Docker host run python3 start_host.py
from the reviewed export in a private terminal. It creates a protected .env,
issues independent codes and starts the publisher after confirmation. Do not
put .env or member codes inside the site directory. For an existing deployment
keep its settings and use the same compose files on every restart.
"""
    def managed():
        return {**publisher_files(host,access,server),
                "start_host.py":Path(__file__).with_name("site_start.py").read_text(encoding="utf-8"),"releases.py":Path(__file__).with_name("site_releases.py").read_text(encoding="utf-8"),
                "Caddyfile.releases":server.replace("root * /srv\n","root * /srv/live\n"),
                "compose.releases.yaml":("services:\n  site:\n    volumes:\n"
                    "      - ./published:/srv:ro\n      - ./Caddyfile.releases:/etc/caddy/Caddyfile:ro\n")}
    if not backend:
        return {"Caddyfile":server,"compose.yaml":compose,"HOSTING.md":instructions,**managed()}
    server=server.replace("    file_server\n", """    handle /_april/oauth/* {
        reverse_proxy storage:8080 {
            header_up -Authorization
        }
    }
    handle /_april/* {
        reverse_proxy storage:8080 {
            header_up -Authorization
            header_up -Cookie
        }
    }
    handle {
        @pages {
            method GET
            path / *.html
        }
        forward_auth @pages storage:8080 {
            uri /count
            header_up -Authorization
            header_up -Cookie
        }
        file_server
    }
""")
    compose=compose.replace("./site:/srv:ro","./${SITE_RELEASE:-site}:/srv:ro")
    compose=compose.replace("\nvolumes:\n", """
    depends_on:
      - storage
  storage:
    build: ./april-service
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    environment:
      SITE_ORIGIN: "https://"""+host+""""
      SITE_ACCOUNTS: "${SITE_ACCOUNTS:?Set the member digest mapping}"
      SITE_GITHUB_CLIENT_ID: "${SITE_GITHUB_CLIENT_ID:-}"
      SITE_GITHUB_CLIENT_SECRET: "${SITE_GITHUB_CLIENT_SECRET:-}"
      SITE_GOOGLE_CLIENT_ID: "${SITE_GOOGLE_CLIENT_ID:-}"
      SITE_GOOGLE_CLIENT_SECRET: "${SITE_GOOGLE_CLIENT_SECRET:-}"
      SITE_ADMIN: "${SITE_ADMIN:-}"
      SITE_CONNECTIONS_JSON: "${SITE_CONNECTIONS_JSON:-}"
    volumes:
      - records:/data
volumes:
  records:
""")
    instructions=instructions.replace("This configuration serves only the site directory. It does not execute a server backend.",
        "This export runs a separate Python service on the private Compose network. Review all site scripts, which share the member origin.")
    instructions+="""
## Member storage and rollbacks

Before starting, generate an independent code for each member on your server. Run python3 -c 'import secrets,hashlib; k=secrets.token_urlsafe(32); print(k,hashlib.sha256(k.encode()).hexdigest())' privately. Deliver each code only to its member.
Set SITE_ACCOUNTS to a JSON object mapping each unique username to the corresponding SHA-256 hex digest. Set SITE_ADMIN to one username to see daily page request counts. Restart with docker compose up -d --build --force-recreate after changes. Keep the Compose project name and records volume stable.

Sign in at /_april/ for per-member text records and file uploads. The site can also POST application/json to /_april/data on its own origin with X-April-Key supplied by the member. Use op list, save (content), upload (name and base64 data), get (id), or delete (id). Never bundle account codes into the website. A member has up to 100 items, 20 MB total, and 2 MB per upload. Store only material appropriate for this host. The operator controls backups and deletion. Rotate the digest to revoke a code and avoid reusing usernames. The counter includes requests to / and HTML pages, including automated requests. It does not track individual visitors.

Optional member tools are read-only. Set SITE_CONNECTIONS_JSON in the private
host environment to a JSON object keyed by member name. Each entry can map
github to an independent read-only GitHub token for assigned issues and
calendar to a Google Calendar read-only access token for forthcoming events.
Obtain the member's consent and provision separate credentials for each user.
Never reuse APRIL credentials. The host operator controls these credentials.
Rotate expired tokens or remove entries and recreate storage to revoke access.
Members choose a source at /_april/ to fetch up to ten titles. Only serve trusted
site code because all pages on this origin can access the member API.

For member-managed sign-in, use dedicated provider apps. Configure a GitHub App
with read-only issues permissions and its callback at /_april/oauth/github,
or enable Google Calendar API and use a web OAuth client with the redirect
/_april/oauth/calendar. Register the full HTTPS URL at this host in either case.
Set SITE_GITHUB_CLIENT_ID and SITE_GITHUB_CLIENT_SECRET or SITE_GOOGLE_CLIENT_ID
and SITE_GOOGLE_CLIENT_SECRET in the private host environment. Omit the matching
per-user entries from SITE_CONNECTIONS_JSON. Never log callback queries or cookies.
Connect under /_april/ and sign back in after consent. Grants belong to the
member across sessions until disconnect, expiration (at most one hour) or
service restart. Disconnect before signing out to request provider revocation.
Remove app access in provider settings if disconnected by expiry or restart.

To switch versions, copy only the new exported site folder into a new directory such as releases/v2 alongside compose.yaml. Set SITE_RELEASE=releases/v2 and run docker compose up -d --force-recreate site. Keep earlier release folders and their manifests. To roll back set SITE_RELEASE=site or a previous release directory and recreate site. Use only trusted public build directories. Application data persists across static releases.
"""
    return {"Caddyfile":server,"compose.yaml":compose,"HOSTING.md":instructions,**managed(),
            "april-service/runtime.py":Path(__file__).with_name("site_runtime.py").read_text(encoding="utf-8"),
            "april-service/Dockerfile":("FROM python:3.12-alpine\nRUN mkdir /data && chown 65534:65534 /data\n"
                     "COPY runtime.py /runtime.py\nUSER 65534:65534\nCMD [\"python\",\"-B\",\"/runtime.py\"]\n")}


async def live_digest(host,transport=None):
    import httpx
    from remote_client import public_host
    configuration(host,"public")
    host=host.strip().lower()
    if transport is None:
        await public_host(host)
    try:
        async with httpx.AsyncClient(transport=transport,timeout=10,trust_env=False,follow_redirects=False) as client:
            async with client.stream("GET","https://"+host+"/april-release.txt",
                                     headers={"Accept-Encoding":"identity","Cache-Control":"no-cache"}) as res:
                if res.status_code==401:
                    raise ChatError("This site requires authentication. Check the marker in your browser.")
                if res.status_code!=200 or res.headers.get("content-encoding","identity")!="identity":
                    raise ValueError()
                data=bytearray()
                async for part in res.aiter_bytes(256):
                    data.extend(part)
                    if len(data)>65:
                        raise ValueError()
                if not re.fullmatch(rb"[a-f0-9]{64}\n?",data):
                    raise ValueError()
                return data.decode().strip()
    except (httpx.HTTPError,ValueError):
        raise ChatError("No valid managed release marker was found at that HTTPS domain.") from None


def publisher_files(host,access,server):
    """Optional Compose overlay for remote activation with a separate origin."""
    control="publish."+host
    return {
        "gateway/site_gateway.py":Path(__file__).with_name("site_gateway.py").read_text(),
        "gateway/site_releases.py":Path(__file__).with_name("site_releases.py").read_text(),
        "gateway/Dockerfile":"""FROM python:3.12-alpine
RUN mkdir /releases && chown 65534:65534 /releases
COPY site_gateway.py site_releases.py /app/
USER 65534:65534
CMD ["python","-B","/app/site_gateway.py"]
""",
        "Caddyfile.publish":server.replace("root * /srv\n","root * /srv/live\n")+
            "\n"+control+" {\n    request_body {\n        max_size 96MB\n    }\n    reverse_proxy gateway:8081\n}\n",
        "compose.publish.yaml":"""services:
  site:
    depends_on:
      - gateway
    volumes:
      - releases:/srv:ro
      - ./Caddyfile.publish:/etc/caddy/Caddyfile:ro
  gateway:
    build: ./gateway
    restart: unless-stopped
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    environment:
      RELEASE_HOST: '"""+host+"""'
      RELEASE_ACCESS: '"""+access+"""'
      RELEASE_KEY_HASH: "${RELEASE_KEY_HASH:?Configure the SHA256 publisher key digest}"
    tmpfs:
      - /tmp:size=96m,mode=1777
    volumes:
      - releases:/releases
volumes:
  releases:
"""}


async def gateway(host, key, request, transport=None):
    import httpx
    from remote_client import public_host
    configuration(host,"public")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}",key):
        raise ChatError("Use the 43-character publisher key for this site.")
    endpoint="publish."+host
    if transport is None:
        await public_host(endpoint)
    try:
        async with httpx.AsyncClient(timeout=90,transport=transport,follow_redirects=False,trust_env=False) as client:
            async with client.stream("POST","https://"+endpoint+"/v1/releases",
                    headers={"Authorization":"Bearer "+key},json=request) as response:
                response.raise_for_status()
                data=bytearray()
                async for part in response.aiter_bytes():
                    data.extend(part)
                    if len(data)>20000:
                        raise ValueError()
        import json
        result=json.loads(data)
        if (set(result)!={"current","versions","host","access"} or result["host"]!=host or
                result["access"] not in ("restricted","public") or not isinstance(result["versions"],list)
                or len(result["versions"])>32 or not all(re.fullmatch("[a-f0-9]{64}",v) for v in result["versions"])
                or result["current"] not in ["none",*result["versions"]]
                or request.get("target",result["current"])!=result["current"]):
            raise ValueError()
        return result
    except (httpx.HTTPError,TypeError,KeyError,ValueError,RecursionError):
        raise ChatError("Publisher did not confirm the release. Read current versions before retrying.") from None
