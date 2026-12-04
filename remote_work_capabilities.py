"""Native owner-reviewed controls for an optional independently hosted worker."""
import asyncio
import json

from chat import ChatError
from native_secrets import secret_prompt
from remote_client import RemoteClient,endpoint_url
from remote_worker import RemoteError,validate_job


class RemoteWorkCapabilitiesMixin:
    def _init_remote_work(self):
        self.remote_work=RemoteClient(self.store,self.connections.backend)

    def _reset_remote_work(self):
        if hasattr(self,"remote_work"):self.remote_work.cache.clear()

    def _remote_work_state(self):
        return {"remote_worker":self.remote_work.state(self.owner)}

    def _remote_action(self,fn):
        def action():
            try:return fn()
            except RemoteError as exc:raise ChatError(str(exc)) from None
        return self._action(action)

    def connect_remote_worker(self,endpoint):
        def action():
            owner=self._require();url=endpoint_url(endpoint)
            if not self._window.create_confirmation_dialog("Connect your hosted worker?",url+"\n\nThis independently hosted service will receive jobs you submit and store their results. Configure its ChatGPT-plan and read-only provider credentials separately on the server. Its API key stays in this Mac's Keychain. Hosting and plan usage may incur costs. Nothing is deployed by connecting."):
                return False
            token=secret_prompt("Worker API key","Enter the API key provisioned for this APRIL account's namespace on "+url)
            if not token:return False
            return asyncio.run(self.remote_work.connect(owner,url,token))
        return self._remote_action(action)

    def disconnect_remote_worker(self):
        def action():
            owner=self._require()
            if not self._window.create_confirmation_dialog("Disconnect this worker?","Remove its API key from this Mac. Already submitted remote jobs and schedules continue on the server; pause or cancel them first if desired."):return False
            return self.remote_work.disconnect(owner)
        return self._remote_action(action)

    def remote_worker_jobs(self):return self._remote_action(lambda:asyncio.run(self.remote_work.jobs(self._require())))
    def remote_worker_schedules(self):return self._remote_action(lambda:asyncio.run(self.remote_work.schedules(self._require())))

    def submit_remote_job(self,spec):
        def action():
            owner=self._require();checked=validate_job(spec);endpoint=self.remote_work.config(owner)["endpoint"]
            if not self._window.create_confirmation_dialog("Submit this read-only remote job?",endpoint+"\n\n"+json.dumps(checked,ensure_ascii=False,indent=2)+"\n\nThe server runs with its configured credentials and plan allowance even when this Mac is asleep."):return False
            return asyncio.run(self.remote_work.submit(owner,checked))
        return self._remote_action(action)

    def submit_remote_schedule(self,spec,first_run,interval_seconds):
        def action():
            owner=self._require();checked=validate_job(spec);schedule={"first_run":first_run,"interval_seconds":interval_seconds}
            endpoint=self.remote_work.config(owner)["endpoint"]
            if not self._window.create_confirmation_dialog("Schedule this read-only remote job?",endpoint+"\n\n"+json.dumps({"job":checked,**schedule},ensure_ascii=False,indent=2)+"\n\nThis repeats on the server until paused. Each run uses the server account's plan allowance. Failed or interrupted runs pause the schedule."):return False
            return asyncio.run(self.remote_work.submit(owner,checked,schedule=schedule))
        return self._remote_action(action)

    def set_remote_schedule(self,ident,enabled):
        def action():
            owner=self._require()
            if type(enabled) is not bool:raise ChatError("Choose whether the remote schedule is enabled.")
            if not self._window.create_confirmation_dialog("Change remote schedule?",("Enable" if enabled else "Pause")+" schedule "+str(ident)+" on the connected worker?"):return False
            return asyncio.run(self.remote_work.change_schedule(owner,ident,enabled))
        return self._remote_action(action)

    def cancel_remote_job(self,ident):
        def action():
            owner=self._require()
            if not self._window.create_confirmation_dialog("Cancel remote job?","Cancel job "+str(ident)+"? Completed results remain available."):return False
            return asyncio.run(self.remote_work.cancel(owner,ident))
        return self._remote_action(action)

    def remove_remote_job(self,ident):
        def action():
            owner=self._require()
            if not self._window.create_confirmation_dialog("Remove remote job receipt?","Delete completed job "+str(ident)+" and its result from the connected worker? Any conversation already imported into APRIL remains."):return False
            return asyncio.run(self.remote_work.remove(owner,ident))
        return self._remote_action(action)

    def remove_remote_schedule(self,ident):
        def action():
            owner=self._require()
            if not self._window.create_confirmation_dialog("Remove remote schedule?","Remove schedule "+str(ident)+" and stop future runs? Jobs already queued or running keep their separate cancellation controls."):return False
            return asyncio.run(self.remote_work.remove_schedule(owner,ident))
        return self._remote_action(action)

    def import_remote_result(self,ident):
        return self._remote_action(lambda:asyncio.run(self.remote_work.import_result(self._require(),ident)))
