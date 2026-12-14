"""Single-use SSH stdio transport for an owner's existing loopback APRIL worker."""
import asyncio
import os
import re
import httpx

from remote_worker import RemoteError


def destination(value):
    if not isinstance(value,str) or not re.fullmatch(
            r"ssh://[A-Za-z_][A-Za-z0-9_-]{0,62}@[a-zA-Z0-9][a-zA-Z0-9.-]{0,200}",value):
        raise RemoteError("Use ssh://user@hostname with a known host key and the default SSH port.")
    return value[6:]


def arguments(endpoint):
    return ["/usr/bin/ssh","-F","/dev/null","-T","-x","-a","-o","BatchMode=yes",
            "-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no","-o","ConnectTimeout=10",
            "-o","PermitLocalCommand=no","-o","ProxyCommand=none","-o","ControlMaster=no",
            "-o","ControlPath=none","-W","127.0.0.1:8769",destination(endpoint)]


async def read_reply(stream):
    header=await stream.readuntil(b"\r\n\r\n")
    lines=header[:-4].split(b"\r\n")
    match=re.fullmatch(rb"HTTP/1\.[01] ([1-5][0-9]{2}) [^\r\n]*",lines[0])
    sizes=[line.partition(b":")[2].strip() for line in lines if line.lower().startswith(b"content-length:")]
    if (not match or len(header)>16384 or len(sizes)!=1 or not re.fullmatch(rb"\d{1,7}",sizes[0])
            or int(sizes[0])>1_000_000 or any(x.lower().startswith(b"transfer-encoding:") for x in lines)):
        raise ValueError()
    return httpx.Response(int(match[1]),content=await stream.readexactly(int(sizes[0])))


class WorkerSSH(httpx.AsyncBaseTransport):
    def __init__(self,endpoint):
        self.argv=arguments(endpoint)

    async def handle_async_request(self,request):
        if (request.url.host!="worker.invalid" or request.method not in ("GET","POST","DELETE","PATCH")
                or not re.fullmatch(rb"/v1/[a-zA-Z0-9_./?=&:-]{1,400}",request.url.raw_path)
                or b".." in request.url.raw_path):
            raise RemoteError("Unsupported worker request.")
        body=await request.aread()
        if len(body)>1_000_000:
            raise RemoteError("Worker payload exceeds the transport limit.")
        auth=request.headers["Authorization"]
        account=request.headers["X-April-Owner"]
        if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{32,256}",auth) or not re.fullmatch(r"[a-f0-9]{64}",account):
            raise RemoteError("Check your worker identity.")
        data=(request.method+" "+request.url.raw_path.decode()+" HTTP/1.0\r\nHost: 127.0.0.1:8769\r\n"
              "Content-Type: application/json\r\nConnection: close\r\nAuthorization: "+auth+
              "\r\nX-April-Owner: "+account+"\r\nContent-Length: "+str(len(body))+"\r\n\r\n").encode()+body
        proc=None
        try:
            async with asyncio.timeout(35):
                proc=await asyncio.create_subprocess_exec(*self.argv,stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,limit=16384,
                    env={k:os.environ[k] for k in ("HOME","USER","SSH_AUTH_SOCK") if k in os.environ})
                proc.stdin.write(data)
                await proc.stdin.drain()
                return await read_reply(proc.stdout)
        except (ValueError,OSError,asyncio.IncompleteReadError,asyncio.LimitOverrunError):
            raise RemoteError("SSH job status unconfirmed. Check the host key and loopback worker. Refresh before submitting again.") from None
        finally:
            if proc:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                try:
                    await asyncio.wait_for(proc.communicate(),timeout=3)
                except (OSError,TimeoutError):
                    pass
