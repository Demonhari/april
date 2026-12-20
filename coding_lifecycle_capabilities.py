"""Native controls that join setup, a saved coding goal and real evidence."""
import asyncio
import hashlib
import json

from chat import ChatError
from coding_lifecycle import CodingLifecycle, goal_prompt, repository_target
from git_changes import GitClient
from git_workspace import capture_source
import repository_bootstrap
import website_release


class CodingLifecycleMixin:
    def _site_release_cache(self):
        cache = getattr(self, "_site_releases", None)
        if cache is None:
            cache = self._site_releases = website_release.SiteReleases()
        return cache

    def _clear_site_releases(self):
        cache = getattr(self, "_site_releases", None)
        if cache:
            cache.clear()
        self._site_deploy_reviews = {}
        self._site_deploy_receipts = {}
        queue = getattr(self, "_site_deploy_queue", None)
        if queue:
            queue.clear()

    def _check_site_source(self, owner, plan):
        if self._require() != owner or capture_source(self.code_workspace, owner)["digest"] != plan["source_digest"]:
            raise ChatError("The account or project source changed. Prepare a fresh website handoff.")
        current = website_release.capture_static(self.code_workspace, owner, plan["build"]["path"])
        if current["digest"] != plan["build"]["digest"] or current["identity"] != plan["build"]["identity"]:
            raise ChatError("The captured website build changed. Prepare a fresh handoff before exporting or deploying.")

    def prepare_site_release(self, repository, branch="main", build_command=""):
        def action():
            owner = self._require()
            settings = website_release.build_settings(repository, branch, build_command)
            self.code_workspace._require(owner)
            selected = self._pick("FOLDER")
            if selected is None:
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Choose the website build again.")
            source = capture_source(self.code_workspace, owner)
            build = website_release.capture_static(self.code_workspace, owner, selected)
            if self._require() != owner or capture_source(self.code_workspace, owner)["digest"] != source["digest"]:
                raise ChatError("The source changed during build inspection. Prepare the handoff again.")
            proof = self.code_workflow.evidence(owner, self.code_workspace, source)
            evidence = {key: proof.get(key) for key in ("successful_commands", "failed_commands", "acceptance")}
            evidence["build_command_receipts"] = [{"command": row.get("command"), "exit_code": row.get("exit_code")}
                for row in proof.get("commands", []) if row.get("command") == settings["build_command"]]
            return self._site_release_cache().add(owner, self.code_workspace, source, build, settings, evidence)
        return self._action(action)

    def check_site_release(self,ident,host):
        def action():
            from site_host import configuration,live_digest
            owner=self._require()
            plan=self._site_release_cache().get(owner,self.code_workspace,ident)
            configuration(host,"public")
            domain=host.lower().strip()
            if not self._confirm_native("Check published build marker?",
                    f"Read https://{domain}/april-release.txt once without credentials. Compare the reported "
                    "digest with the captured output. This does not check individual pages.") or owner!=self.owner:
                return False
            digest=asyncio.run(live_digest(domain))
            self._site_release_cache().get(owner,self.code_workspace,ident)
            return {"digest":digest,"matched":digest==plan["build"]["digest"]}
        return self._action(action)

    def export_site_release(self, ident, host=None, access='restricted', backend=False):
        def action():
            owner = self._require()
            plan = self._site_release_cache().get(owner, self.code_workspace, ident)
            self._check_site_source(owner, plan)
            hosting=None
            if host is not None:
                from site_host import configuration
                configuration(host,access,backend)
                hosting=(host,access,backend)
            path = self._pick("SAVE", save_filename="april-website-handoff.zip")
            if path is None:
                return False
            self._check_site_source(owner, plan)
            data = website_release.SiteReleases.archive(plan,hosting)
            if not self._save_bytes(path, data):
                return False
            return {"saved": True, "name": path.name, "sha256": hashlib.sha256(data).hexdigest(),
                "source_digest": plan["source_digest"], "build_digest": plan["build"]["digest"], "deployed": False,
                "next_step": ("See HOSTING.md for the "+access+" Caddy configuration for "+host+". " if hosting else "") +
                    "The ZIP contains the exact static output, per-file hashes and optional Render configuration. Review the files and create any new hosting service in your own provider account. Existing Render sites use a separate exact-commit deployment review."}
        return self._action(action)

    def _site_publication(self, owner, plan):
        source = capture_source(self.code_workspace, owner)
        if source["digest"] != plan["source_digest"]:
            raise ChatError("The website source changed. Prepare again.")
        status = self._coding_lifecycle_store().status(owner, self.code_workspace, self.code_workflow, source, self.execution.status())
        if status.get("acceptance", {}).get("status") in {"pending", "failed"}:
            raise ChatError("Complete the current source's acceptance checks before preparing deployment.")
        summary = status.get("publication")
        publication = self.code_workflow.publication(owner, summary["id"]) if summary else None
        return publication, status.get("ci")

    def _site_connection_identity(self, owner, provider):
        record = self.connections.get(owner, provider)
        identity = record.get("connection_id") if isinstance(record, dict) else None
        if not isinstance(identity, str) or not identity:
            raise ChatError("Reconnect " + ("GitHub" if provider == "github" else "Render") + " before preparing a website deployment.")
        return identity

    def _check_site_connections(self, owner, identities):
        if self._require() != owner:
            raise ChatError("The account changed. Prepare a fresh website deployment review.")
        if not self.write_state.get("render") or not self.connections.write_status(owner).get("render"):
            raise ChatError("Render authorization changed. Prepare a fresh review.")
        for provider, identity in identities.items():
            if self._site_connection_identity(owner, provider) != identity:
                raise ChatError(("GitHub" if provider == "github" else "Render") + " connection changed. Prepare a fresh website deployment review.")

    def _refresh_site_ci(self, owner, publication, identities):
        from publication_checks import publication_checks
        if not publication:
            raise ChatError("Publish the current reviewed source to GitHub before preparing deployment.")
        self._check_site_connections(owner, identities)
        token = self.connections.token(owner, "github")
        self._check_site_connections(owner, identities)
        result = asyncio.run(publication_checks(publication, token))
        self._check_site_connections(owner, identities)
        # Record the actual new read, including a failed/incomplete result. A
        # saved green receipt is never consulted as deployment authorization.
        self._coding_lifecycle_store().record_ci(owner, publication, result)
        return result

    def prepare_site_deployment(self, ident, service_id):
        def action():
            from reviewed_actions import ActionQueue, validate_action
            owner = self._require()
            if not self.write_state.get("render"):
                raise ChatError("Connect Render and enable its reviewed actions before preparing deployment.")
            plan = self._site_release_cache().get(owner, self.code_workspace, ident)
            self._check_site_source(owner, plan)
            publication, _ = self._site_publication(owner, plan)
            identities = {provider: self._site_connection_identity(owner, provider) for provider in ("github", "render")}
            service = asyncio.run(website_release.read_static_service(service_id, self.connections.token(owner, "render")))
            ci = self._refresh_site_ci(owner, publication, identities)
            self._check_site_source(owner, plan)
            self._check_site_connections(owner, identities)
            spec = validate_action(website_release.check_target(plan, service, publication, ci))
            queue = getattr(self, "_site_deploy_queue", None)
            if queue is None:
                queue = self._site_deploy_queue = ActionQueue()
            review = queue.add(owner, spec)
            contexts = getattr(self, "_site_deploy_reviews", {})
            contexts = {key: value for key, value in contexts.items() if key in queue.pending}
            contexts[review["id"]] = {"owner": owner, "release_id": ident, "service": service,
                "connections": identities, "publication_id": publication["id"], "chat_id": publication["chat_id"]}
            self._site_deploy_reviews = contexts
            review["preview"] = json.dumps({"action": spec, "service": service, "source_digest": plan["source_digest"],
                "published_branch": publication["branch"], "ci": {"state": ci["ci_state"], "checked_at": ci["checked_at"],
                    "source": "Fresh GitHub read for this exact published commit", "checked_again_after_approval": True},
                "notice": "This starts a new deployment on this existing service and may replace its public site. Render rebuilds this exact commit; captured local output is not uploaded. No new service is created. GitHub CI and service configuration are read again after native approval. Provider state is not atomically locked by these reads; a later concurrent change can still race the deployment request."}, ensure_ascii=False, indent=2)
            return review
        return self._action(action)

    def approve_site_deployment(self, ident):
        def action():
            from reviewed_actions import execute_action
            owner = self._require()
            queue = getattr(self, "_site_deploy_queue", None)
            context = getattr(self, "_site_deploy_reviews", {}).pop(ident, None) if isinstance(ident, str) else None
            if not queue or not context or context["owner"] != owner:
                raise ChatError("Prepare a current website deployment review first.")
            spec = queue.take(owner, ident)
            plan = self._site_release_cache().get(owner, self.code_workspace, context["release_id"])
            self._check_site_source(owner, plan)
            self._check_site_connections(owner, context["connections"])
            if not self._confirm_native("Deploy this website commit?", "Existing Render site: " + context["service"]["name"] +
                    "\nService: " + context["service"]["id"] + "\nCommit: " + spec["arguments"]["commit_sha"] +
                    "\nBuild: " + plan["build_command"] + "\nPublish directory: " + plan["publish_path"] +
                    "\n\nThis may replace the site's public content. It rebuilds the reviewed GitHub commit only if a fresh GitHub CI read still passes after this approval. No automatic retries."):
                return False
            self._check_site_source(owner, plan)
            self._check_site_connections(owner, context["connections"])
            token = self.connections.token(owner, "render")
            self._check_site_connections(owner, context["connections"])
            service = asyncio.run(website_release.read_static_service(context["service"]["id"], token))
            if service != context["service"]:
                raise ChatError("The Render service configuration changed. Prepare a fresh deployment review.")
            publication, _ = self._site_publication(owner, plan)
            if not publication or publication["id"] != context["publication_id"]:
                raise ChatError("Publication evidence changed. Prepare a fresh deployment review.")
            ci = self._refresh_site_ci(owner, publication, context["connections"])
            self._check_site_source(owner, plan)
            self._check_site_connections(owner, context["connections"])
            if website_release.check_target(plan, service, publication, ci) != spec:
                raise ChatError("Publication evidence changed. Prepare a fresh deployment review.")
            receipt_id = self.ledger.receipt(owner, context["chat_id"], "render", "deploy_commit", "pending", spec,
                {"note": "Approved existing-site deployment; awaiting the provider response.",
                 "ci_checked_at": ci["checked_at"], "ci_commit": ci["commit"]}, ident)
            try:
                result = asyncio.run(execute_action(spec, token))
            except Exception:
                self.ledger.receipt_update(owner, receipt_id, "uncertain", {"note": "No confirmed result. Inspect Render deployments before retrying.",
                    "ci_checked_at": ci["checked_at"], "ci_commit": ci["commit"]})
                raise
            result = {**result, "ci_checked_at": ci["checked_at"], "ci_commit": ci["commit"],
                "ci_note": "Complete currently reported GitHub checks were refreshed after native approval; this is not a test-coverage or branch-rule certification."}
            self.ledger.receipt_update(owner, receipt_id, "succeeded", result)
            receipts = getattr(self, "_site_deploy_receipts", {})
            receipts[result["deploy_id"]] = {"owner": owner, "folder": plan["folder"], "service_id": service["id"],
                "commit": spec["arguments"]["commit_sha"], "url": service["url"], "receipt_id": receipt_id,
                "chat_id": context["chat_id"], "connection_id": context["connections"]["render"]}
            self._site_deploy_receipts = dict(list(receipts.items())[-20:])
            return {**result, "site_url": service["url"]}
        return self._action(action)

    def _site_deployment(self, owner, deploy_id):
        receipt = getattr(self, "_site_deploy_receipts", {}).get(deploy_id) if isinstance(deploy_id, str) else None
        if not receipt or receipt["owner"] != owner or receipt["folder"] != str(self.code_workspace._require(owner)):
            raise ChatError("Select a website deployment started in this account and workspace session.")
        return receipt

    def _read_site_deployment(self, owner, deploy_id):
        from connections import read_connected
        receipt = self._site_deployment(owner, deploy_id)
        connection = self._site_connection_identity(owner, "render")
        if receipt.get("connection_id", connection) != connection:
            raise ChatError("The Render connection changed after deployment. Inspect the site in your provider account.")
        token = self.connections.token(owner, "render")
        def current():
            if (self._require() != owner or self._site_deployment(owner, deploy_id) is not receipt
                    or self._site_connection_identity(owner, "render") != connection):
                raise ChatError("The account, workspace or connection changed. Check the current deployment again.")
        current()
        result = asyncio.run(read_connected("render", "deployment_status", {"service_id": receipt["service_id"],
            "deploy_id": deploy_id}, token))
        current()
        matches = result.get("commit", {}).get("id") == receipt["commit"]
        return {**result, "requested_commit": receipt["commit"], "commit_matches": matches,
            "deployment_succeeded": bool(matches and result.get("status") == "live"), "site_url": receipt["url"],
            "note": "Provider status and exact commit were checked. Run visible-text checks to observe selected live pages."}

    def site_deployment_status(self, deploy_id):
        return self._action(lambda: self._read_site_deployment(self._require(), deploy_id))

    def check_site_pages(self, deploy_id, checks):
        def action():
            from site_acceptance import validate_checks, check_browser, review_text
            owner = self._require()
            receipt = self._site_deployment(owner, deploy_id)
            selected = validate_checks(receipt["url"], checks)
            browser = self.browser
            if browser is None:
                raise ChatError("Enable Browser in Capabilities before checking live pages.")
            connection = self._site_connection_identity(owner, "render")
            def current():
                if (self._require() != owner or self.browser is not browser
                        or self._site_deployment(owner, deploy_id) is not receipt
                        or self._site_connection_identity(owner, "render") != connection):
                    raise ChatError("The account, browser, workspace or provider connection changed. Check the website again.")
            current()
            if not self._confirm_native("Check live website pages?", review_text(receipt["commit"], selected)):
                return False
            current()
            status = self._read_site_deployment(owner, deploy_id)
            if not status["deployment_succeeded"]:
                raise ChatError("The exact deployed commit is not currently live. Check its provider status first.")
            current()
            observed = asyncio.run(check_browser(browser, owner, selected, current))
            current()
            # A historical deployment can be replaced while its pages are read.
            # Never label observed text with a commit that is no longer live.
            after = self._read_site_deployment(owner, deploy_id)
            if not after["deployment_succeeded"]:
                raise ChatError("The deployment changed during observation. No result was accepted for the previous commit.")
            current()
            results = observed.get("checks", [])
            complete = len(results) == len(selected) and all(
                row.get("matched") is True and not row.get("controls_incomplete")
                and row.get("path") == check["path"] and row.get("text") == check["text"]
                and row.get("kind", "text") == check.get("kind", "text")
                for row, check in zip(results, selected))
            passed = complete and observed.get("all_matched") is True
            result = {**observed, "all_matched": passed, "deploy_id": deploy_id, "service_id": receipt["service_id"],
                "commit": receipt["commit"], "site_url": receipt["url"]}
            chat_id = receipt.get("chat_id")
            if chat_id:
                self.store._require(owner, chat_id)
                result["receipt_id"] = self.ledger.receipt(owner, chat_id, "browser", "site_page_checks", "succeeded" if passed else "failed",
                    {"deploy_id": deploy_id, "commit": receipt["commit"], "checks": selected}, result)
            return result
        return self._action(action)

    def save_code_acceptance(self, checks):
        def action():
            from coding_acceptance import AcceptanceChecks
            owner = self._require()
            goal = self._coding_lifecycle_store().get(owner, self.code_workspace)
            if not goal:
                raise ChatError("Save a project goal before adding its acceptance checks.")
            return AcceptanceChecks(self.store).save(owner, self.code_workspace, goal["chat_id"], checks)
        return self._action(action)

    def observe_code_acceptance(self, check_id, passed, note):
        def action():
            from coding_acceptance import AcceptanceChecks
            owner = self._require()
            source = capture_source(self.code_workspace, owner)
            def confirm(check, expected, result, observation):
                approved = self._confirm_native("Record your acceptance observation?", check["label"] +
                    "\nResult: " + ("Passed" if result else "Failed") + "\n" + observation +
                    "\n\nSource: " + expected["digest"] +
                    "\nThis records your observation for these source bytes. It does not run a test or prove an automated result.")
                if not approved:
                    return False
                if self._require() != owner or capture_source(self.code_workspace, owner)["digest"] != expected["digest"]:
                    raise ChatError("The account or source changed. Check the current source before recording the observation.")
                return True
            return AcceptanceChecks(self.store).observe(owner, self.code_workspace, source, check_id, passed, note, confirm)
        return self._action(action)

    def _coding_lifecycle_store(self):
        value = getattr(self, "_coding_lifecycle", None)
        if value is None or value.store is not self.store:
            value = self._coding_lifecycle = CodingLifecycle(self.store)
        return value

    def save_code_goal(self, chat_id, goal, verification, repository="", branch="main"):
        def action():
            owner = self._require()
            if self._chat_store(owner, chat_id) is self.temporary:
                raise ChatError("Use a saved conversation for a resumable coding goal.")
            return self._coding_lifecycle_store().save(owner, self.code_workspace, chat_id, goal, verification, repository, branch)
        return self._action(action)

    def code_goal_status(self):
        def action():
            owner = self._require()
            folder = self.code_workspace._require(owner)
            lifecycle = self._coding_lifecycle_store()
            runtime = self.execution.status()
            try:
                source = capture_source(self.code_workspace, owner)
            except (ChatError, OSError, ValueError) as exc:
                same = runtime.get("workspace") == str(folder)
                return {"goal": lifecycle.get(owner, self.code_workspace), "source": {"error": str(exc)},
                    "changed_files": None, "verification": {"successful_commands": 0, "failed_commands": 0, "commands": []},
                    "runtime": {"enabled": bool(runtime.get("enabled") and same), "running": bool(runtime.get("running") and same)},
                    "publication": None, "ci": None, "older_publications": 0,
                    "next_step": "The saved goal can run after environment setup. Select an inspectable Git repository root to bind source and publication evidence.",
                    "note": "No source snapshot or matching verification could be established. Review actual command output in Activity; no publication or CI is claimed."}
            return lifecycle.status(owner, self.code_workspace, self.code_workflow, source, runtime)
        return self._action(action)

    def run_code_goal(self, model):
        with self.guard:
            try:
                owner = self._require()
                goal = self._coding_lifecycle_store().get(owner, self.code_workspace)
                if not goal:
                    raise ChatError("Save a project goal and verification requirement first.")
                from coding_acceptance import AcceptanceChecks
                checks = AcceptanceChecks(self.store).definitions(owner, self.code_workspace)
                prompt = goal_prompt(goal)
                if checks:
                    import json
                    prompt += ("\n\nOwner-defined acceptance checks (exact command text and working directory must match runtime receipts; "
                        "manual checks require an owner observation, never claim to have performed them):\n" + json.dumps(checks, ensure_ascii=False))
                return self.run_code_task(goal["chat_id"], prompt, model)
            except (ChatError, RuntimeError) as exc:
                return {"error": str(exc)}

    def export_repository_bootstrap(self, repository, branch="main", dependencies=False):
        def action():
            if type(dependencies) is not bool:
                raise ChatError("Choose checkout only or a separate dependency review.")
            owner = self._require()
            repository_name, branch_name = repository_target(repository, branch)
            if not self.connection_state.get("github"):
                raise ChatError("Connect GitHub to pin the selected repository before exporting checkout setup.")
            token = self.connections.token(owner, "github")
            async def pin():
                async with GitClient(repository_name, token) as client:
                    return await client.head(branch_name)
            head = asyncio.run(pin())
            parent = self._pick("FOLDER")
            if parent is None:
                return False
            plan = repository_bootstrap.clone_plan(repository_name, branch_name, head, parent)
            if not self._confirm_native("Export exact repository checkout?", repository_name + "\nBranch: " + branch_name + "\nCommit: " + head +
                    "\nDestination: " + plan["parent"] + "/" + plan["name"] +
                    "\n\nThe standalone program creates a new folder after you review it in Terminal. No APRIL credentials are exported. Git may request private-repository authorization directly. Existing files and submodules are left alone." +
                    (" Review npm and Python dependency downloads separately in Terminal before installation." if dependencies else " No packages will be installed.")):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Export a fresh checkout program.")
            current = repository_bootstrap.clone_plan(repository_name, branch_name, head, parent)
            if current["parent_identity"] != plan["parent_identity"]:
                raise ChatError("The destination changed. Export a fresh checkout program.")
            path = self._pick("SAVE", save_filename="april-checkout-" + plan["name"][:60] + ".py")
            if path is None or not self._save_bytes(path, repository_bootstrap.program(plan, dependencies=dependencies)):
                return False
            return {"saved": True, "name": path.name, "repository": repository_name, "head": head,
                "destination": plan["parent"] + "/" + plan["name"],
                "next_step": "Run this program with Python 3.11+ in Terminal, then choose the new folder in Coding workspace. It pins the reviewed commit and never executes project code."}
        return self._action(action)

    def managed_site(self,chat_id,host,operation,ident="",target=""):
        def action():
            import base64
            from native_secrets import secret_prompt
            from site_host import configuration,gateway
            owner=self._require()
            if self._chat_store(owner,chat_id) is not self.store or operation not in ("status","publish","activate"):
                raise ChatError("Open a saved conversation and choose a publication action.")
            configuration(host,"public")
            domain=host.strip().lower()
            key=secret_prompt("Publisher · publish."+domain,"Enter this publisher’s dedicated key to read release status. Used for this action only.")
            if not key or self.owner!=owner:
                return False
            previous=asyncio.run(gateway(domain,key,{"action":"status"}))
            if operation=="status":
                return previous
            request={"action":operation,"expected":previous["current"]}
            detail=""
            if operation=="publish":
                plan=self._site_release_cache().get(owner,self.code_workspace,ident)
                self._check_site_source(owner,plan)
                if plan["verification"].get("acceptance",{}).get("status") in ("failed","pending"):
                    raise ChatError("Resolve the project acceptance requirements first.")
                build=plan["build"]
                version=build["digest"]
                detail=f"Upload {len(build['manifest'])} files · {build['bytes']} bytes. Review the file hashes in the captured handoff."
                request.update(manifest=build["manifest"],data=[
                    base64.b64encode(build["files"][r["path"]]).decode() for r in build["manifest"]])
            else:
                if target not in previous["versions"]:
                    raise ChatError("Choose a version saved on this host.")
                version=target
            if version==previous["current"]:
                raise ChatError("This version is already active.")
            request["target"]=version
            if not self._confirm_native("Switch the live website?",
                    f"https://{domain} · {previous['access']} access\nFrom {previous['current']}\nTo {version}\n"+detail+
                    "\nThis changes the live pages immediately. Existing member data remains in place."):
                return False
            if owner!=self.owner:
                raise ChatError("Account changed.")
            if operation=="publish":
                self._check_site_source(owner,plan)
            receipt=self.ledger.receipt(owner,chat_id,"site",operation,"pending",
                            {"host":domain,"from":previous["current"],"to":version},{})
            try:
                result=asyncio.run(gateway(domain,key,request))
            except Exception:
                self.ledger.receipt_update(owner,receipt,"uncertain",{"note":"Read the publisher status."})
                raise
            self.ledger.receipt_update(owner,receipt,"succeeded",result)
            return result
        return self._action(action)

    def private_site_link(self,ident,revoke=False):
        def action():
            from clipboard import copy_text
            from private_site import pack,upload
            from site_bundle import bundle
            from remote_client import endpoint_url
            owner=self._require()
            client=self.remote_work
            config=client.config(owner)
            origin=endpoint_url(config["endpoint"])
            scope=(owner,client.connection_identity(owner,config))
            if revoke is True:
                latest=getattr(self,"_last_private_site",None)
                if not latest or latest[0]!=scope:
                    raise ChatError("No link issued on this worker in this session.")
                if not self._confirm_native("Revoke the last preview?",origin+"\nPreviously loaded copies will remain accessible.") or self.owner!=owner:
                    return False
                client._assert_connection(owner,config)
                result=asyncio.run(client.request(owner,"POST","/v1/previews",{"id":latest[1],"revoke":True},config=config))
                if result!={"revoked":True}:
                    raise ChatError("Revocation unconfirmed.")
                self._last_private_site=None
                return True
            if revoke is not False:
                raise ChatError("Invalid preview request.")
            plan=self._site_release_cache().get(owner,self.code_workspace,ident)
            self._check_site_source(owner,plan)
            build=plan["build"]
            source,missing=bundle(build["files"])
            package=pack(source)
            if not self._confirm_native("Create private preview link?",
                f"{origin}\nBuild {build['digest']}\n{len(package[2])} encrypted bytes. {missing} unavailable resources.\n"
                "This sends a static website to your trusted worker for ten minutes. Anyone with the link can open and save it. "
                "The browser runs site scripts in a sandbox. No preview API is shared. Copy the link and its key to the clipboard?"):
                return False
            self._check_site_source(owner,plan)
            link=asyncio.run(upload(client,owner,config,package,lambda:self.owner==owner))
            if self.owner!=owner:
                raise ChatError("Account changed. This preview will expire automatically.")
            self._last_private_site=(scope,package[0])
            if not copy_text(link).get("value"):
                raise ChatError("Preview uploaded but copying failed. Revoke it or wait for expiry.")
            return True
        return self._action(action)
