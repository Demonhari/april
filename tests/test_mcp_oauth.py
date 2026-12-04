import base64
import hashlib
import http.client
import json
import threading
import time
import unittest
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from mcp_client import ExtensionError
from mcp_oauth import SERVICE, OAuthFlow, access_token, authorize, discover, forget_grant, public_url, save_grant


ENDPOINT = "https://mcp.example.test/mcp"
ISSUER = "https://auth.example.test/tenant"
RESOURCE = {"resource":ENDPOINT,"authorization_servers":[ISSUER],"scopes_supported":["notes:read"]}
METADATA = {"issuer":ISSUER,"authorization_endpoint":"https://auth.example.test/authorize",
            "token_endpoint":"https://auth.example.test/token","response_types_supported":["code"],
            "code_challenge_methods_supported":["S256"],"token_endpoint_auth_methods_supported":["none"],
            "authorization_response_iss_parameter_supported":True}


class Keys:
    def __init__(self): self.data={}
    def get_password(self,s,k): return self.data.get((s,k))
    def set_password(self,s,k,v): self.data[(s,k)]=v
    def delete_password(self,s,k): self.data.pop((s,k),None)


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.requests=[]; self.resource=dict(RESOURCE); self.metadata=dict(METADATA)
        self.token={"token_type":"Bearer","access_token":"access-one","refresh_token":"refresh-one","expires_in":3600}
        self.challenge='Bearer resource_metadata="https://mcp.example.test/meta", scope="notes:read"'
        self.token_status=200
        self.transport=httpx.MockTransport(self.handler)

    def handler(self,request):
        self.requests.append(request)
        self.assertNotIn("authorization",request.headers)
        url=str(request.url)
        if url==ENDPOINT:
            return httpx.Response(401,headers={"www-authenticate":self.challenge})
        if url in {"https://mcp.example.test/meta","https://mcp.example.test/.well-known/oauth-protected-resource/mcp"}:
            return httpx.Response(200,json=self.resource)
        if url=="https://auth.example.test/.well-known/oauth-authorization-server/tenant":
            return httpx.Response(200,json=self.metadata)
        if url==METADATA["token_endpoint"]:
            return httpx.Response(self.token_status,json=self.token)
        return httpx.Response(404)

    def flow(self):
        return OAuthFlow(discover(ENDPOINT,lambda *_:True,self.transport),"registered-public-client","http://127.0.0.1:45678/oauth/callback")

    def callback(self,flow):
        return {"state":[flow.state],"code":["one-time-code"],"iss":[ISSUER]}

    def test_discovery_uses_resource_and_issuer_metadata_and_native_consent(self):
        approvals=[]
        data=discover(ENDPOINT,lambda *args:approvals.append(args) or True,self.transport)
        self.assertEqual(data["resource"],ENDPOINT)
        self.assertEqual(data["scope"],"notes:read")
        self.assertIn(ISSUER,approvals[0][1])
        self.assertEqual([str(r.url) for r in self.requests],[ENDPOINT,"https://mcp.example.test/meta","https://auth.example.test/.well-known/oauth-authorization-server/tenant"])
        self.challenge="Bearer"
        self.assertEqual(discover(ENDPOINT,lambda *_:True,self.transport)["issuer"],ISSUER)

    def test_refuses_mismatched_audience_issuer_pkce_and_token_destinations(self):
        cases=[("resource","resource","https://other.test/mcp"),
               ("metadata","issuer","https://other.test"),
               ("metadata","code_challenge_methods_supported",["plain"]),
               ("metadata","token_endpoint","https://other.test/token"),
               ("metadata","token_endpoint_auth_methods_supported",["client_secret_post"])]
        for target,key,value in cases:
            self.resource=dict(RESOURCE); self.metadata=dict(METADATA)
            getattr(self,target)[key]=value
            with self.subTest(key=key),self.assertRaises(ExtensionError):
                discover(ENDPOINT,lambda *_:True,self.transport)
        for url in ("http://example.test/mcp","https://127.0.0.1/mcp","https://10.0.0.2/mcp","https://example.test:8443/mcp","https://example.test/a/../b","https://example.test/mcp?token=x"):
            with self.subTest(url=url),self.assertRaises(ExtensionError): public_url(url)

    def test_pkce_resource_binding_state_and_one_time_exchange(self):
        flow=self.flow(); params=parse_qs(urlsplit(flow.authorization_url()).query)
        expected=base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(params["code_challenge"],[expected]); self.assertEqual(params["code_challenge_method"],["S256"])
        self.assertEqual(params["resource"],[ENDPOINT]); self.assertNotIn("access_token",params)
        with self.assertRaises(ExtensionError):flow.exchange({**self.callback(flow),"state":["wrong"]},self.transport)
        self.assertFalse(flow.consumed)
        grant=flow.exchange(self.callback(flow),self.transport)
        sent=parse_qs(self.requests[-1].content.decode())
        self.assertEqual(sent["resource"],[ENDPOINT]); self.assertIn("code_verifier",sent)
        self.assertEqual(grant["access_token"],"access-one"); self.assertEqual(flow.verifier,"")
        with self.assertRaises(ExtensionError):flow.exchange(self.callback(flow),self.transport)

    def test_callback_rejects_duplicates_missing_issuer_and_expiry_without_token_request(self):
        for kind in ("duplicate","issuer","missing","expired","nonascii"):
            flow=self.flow(); callback=self.callback(flow); count=len(self.requests)
            if kind=="duplicate":callback["code"].append("other")
            elif kind=="issuer":callback["iss"]=["https://other.test"]
            elif kind=="missing":del callback["iss"]
            elif kind=="nonascii":callback["state"]=["é"]
            else:flow.deadline=time.monotonic()-1
            with self.subTest(kind=kind),self.assertRaises(ExtensionError):flow.exchange(callback,self.transport)
            self.assertEqual(len(self.requests),count)

    def test_refresh_rotates_only_in_keychain_and_is_server_bound(self):
        flow=self.flow(); grant=flow.exchange(self.callback(flow),self.transport)
        grant["expires_at"]=time.time()-1
        keys=Keys(); save_grant(keys,"account:server",grant)
        self.token={"token_type":"Bearer","access_token":"access-two","refresh_token":"refresh-two","expires_in":3600}
        token=access_token(keys,"account:server",ENDPOINT,"access-service",self.transport)
        self.assertEqual(token,"access-two"); self.assertEqual(keys.get_password("access-service","account:server"),token)
        updated=json.loads(keys.get_password(SERVICE,"account:server")); self.assertEqual(updated["refresh_token"],"refresh-two")
        sent=parse_qs(self.requests[-1].content.decode()); self.assertEqual(sent["resource"],[ENDPOINT]); self.assertEqual(sent["refresh_token"],["refresh-one"])
        with self.assertRaises(ExtensionError):access_token(keys,"other:server",ENDPOINT,"access-service",self.transport)
        with self.assertRaises(ExtensionError):access_token(keys,"account:server","https://other.test/mcp","access-service",self.transport)
        forget_grant(keys,"account:server"); self.assertIsNone(keys.get_password(SERVICE,"account:server"))

    def test_uncertain_refresh_is_not_replayed_and_tokens_never_redirect(self):
        flow=self.flow(); grant=flow.exchange(self.callback(flow),self.transport); grant["expires_at"]=time.time()-1
        keys=Keys(); save_grant(keys,"owner:server",grant); self.token_status=503
        with self.assertRaises(ExtensionError):access_token(keys,"owner:server",ENDPOINT,"access-service",self.transport)
        count=len(self.requests)
        with self.assertRaises(ExtensionError):access_token(keys,"owner:server",ENDPOINT,"access-service",self.transport)
        self.assertEqual(len(self.requests),count)
        flow=self.flow(); self.token_status=302
        with self.assertRaises(ExtensionError):flow.exchange(self.callback(flow),self.transport)
        self.assertEqual(str(self.requests[-1].url),METADATA["token_endpoint"])

    def test_real_loopback_callback_checks_host_state_and_closes_after_one_code(self):
        threads=[]; results=[]
        def opener(url):
            params=parse_qs(urlsplit(url).query); redirect=urlsplit(params["redirect_uri"][0])
            def callback():
                conn=http.client.HTTPConnection("127.0.0.1",redirect.port,timeout=3)
                query=urlencode({"code":"code","state":params["state"][0],"iss":ISSUER})
                conn.request("GET",redirect.path+"?"+query,headers={"Host":"attacker.test"})
                response=conn.getresponse();results.append(response.status);response.read();conn.close()
                conn=http.client.HTTPConnection("127.0.0.1",redirect.port,timeout=3)
                conn.request("GET",redirect.path+"?"+query)
                response=conn.getresponse();results.append(response.status);response.read();conn.close()
            thread=threading.Thread(target=callback);thread.start();threads.append(thread);return True
        grant=authorize(ENDPOINT,lambda _:"public-client",lambda *_:True,transport=self.transport,opener=opener)
        for thread in threads:thread.join(4)
        self.assertEqual(results,[400,200]);self.assertEqual(grant["access_token"],"access-one")

    def test_cancellation_during_discovery_never_prompts_or_opens_browser(self):
        cancelled = threading.Event()
        def handler(request):
            response = self.handler(request)
            cancelled.set()
            return response
        with self.assertRaisesRegex(ExtensionError, "cancelled"):
            authorize(ENDPOINT, lambda _: self.fail("Cancelled flow prompted for a client ID"),
                      lambda *_: self.fail("Cancelled flow requested further approval"),
                      transport=httpx.MockTransport(handler),
                      opener=lambda _: self.fail("Cancelled flow opened a browser"), cancelled=cancelled.is_set)
        self.assertEqual(len(self.requests), 1)

    def test_cancellation_in_final_approval_never_opens_browser(self):
        cancelled = threading.Event()
        def approve(title, message):
            if title == "Authorize this extension?":
                cancelled.set()
            return True
        with self.assertRaisesRegex(ExtensionError, "cancelled"):
            authorize(ENDPOINT, lambda _: "registered-client", approve, transport=self.transport,
                      opener=lambda _: self.fail("Cancelled flow opened a browser"), cancelled=cancelled.is_set)


if __name__=="__main__":unittest.main()
