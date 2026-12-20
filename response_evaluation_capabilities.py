"""Explicit matched-prompt text evaluations using the signed-in plan flow."""
import asyncio
import hashlib
import json
import threading
import time

from chat import ChatError, guided_prompt, stream
from generation import generation_options
from response_evaluation import cases, input_fingerprint, read_records, markdown_report
from response_evaluation_store import ResponseRuns


class ResponseEvaluationMixin:
    def _evaluation_store(self):
        value = getattr(self, "_response_evaluations", None)
        if value is None or value.store is not self.store:
            value = self._response_evaluations = ResponseRuns(self.store)
        return value

    def response_evaluation_cases(self):
        return self._action(lambda: {"cases": cases(), "note": "Live runs use only selected text cases and the current signed-in model. No memory, private files or connected apps are used. Each case consumes plan usage."}, allow_during_work=True)

    def response_evaluation_runs(self):
        return self._action(lambda: self._evaluation_store().list(self._require()), allow_during_work=True)

    def response_evaluation_report(self, ident, baseline=None):
        return self._action(lambda: self._evaluation_store().report(self._require(), ident, baseline), allow_during_work=True)

    def run_response_evaluation(self, case_ids, model, effort="auto"):
        def action():
            owner = self._require()
            selected_model = next((row for row in self.models if row.get("slug") == model), None)
            if selected_model is None:
                raise ChatError("Choose an available signed-in model.")
            options = generation_options({"effort": effort, "web": False}, model=selected_model)
            if not isinstance(case_ids, list) or not 1 <= len(case_ids) <= 10 or any(not isinstance(value, str) for value in case_ids) or len(set(case_ids)) != len(case_ids):
                raise ChatError("Select one to ten different text evaluation cases.")
            all_cases = {row["id"]: row for row in cases()}
            if any(ident not in all_cases or not all_cases[ident].get("live_text") for ident in case_ids):
                raise ChatError("Live evaluation supports the marked text cases. Capture tool and artifact cases manually.")
            rows = [all_cases[ident] for ident in case_ids]
            if not self._confirm_native("Run these response checks?", "Model: " + model + "\nEffort: " + effort +
                    "\nCases: " + ", ".join(case_ids) +
                    "\n\nEach case sends its displayed prompt/history using your signed-in ChatGPT plan. It uses no memory, web search, local files or app tools. It records actual responses and timing; mechanical checks cannot establish factual correctness. You can stop the run from Running tasks."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Start a fresh evaluation.")
            store = self.store
            evaluation = self._evaluation_store()
            chat_id = store.create(owner)
            store.rename(owner, chat_id, "Response evaluation · " + time.strftime("%Y-%m-%d %H:%M"))
            running = self.tasks.start(owner, chat_id, {})
            running.accepting_input = False
            settings = {"model": model, "effort": options["effort"], "memory": "off", "tools": [], "mode": "text_only"}
            ident = None
            try:
                ident = evaluation.begin(owner, chat_id, rows, settings)
                self.busy = True
                threading.Thread(target=self._run_response_cases, args=(evaluation, owner, ident, running, rows, model, options), daemon=True).start()
            except Exception:
                self.tasks.finish(running, "failed", "The evaluation worker could not start.")
                self.busy = bool(self.tasks.active())
                if ident is not None:
                    evaluation.finish(owner, ident, "failed", "The evaluation worker could not start.")
                raise
            return {"id": ident, "chat_id": chat_id, "cases": len(rows)}
        return self._action(action)

    def _run_response_cases(self, evaluation, owner, ident, running, rows, model, options):
        store, error, state = evaluation.store, "", "failed"
        def current():
            if running.cancelled or self.owner != owner:
                raise asyncio.CancelledError()
        async def execute():
            with self.guard:
                current()
                running.loop = asyncio.get_running_loop()
                running.task = asyncio.current_task()
            for index, case in enumerate(rows):
                current()
                raw_prompt = [*case["history"], {"role": "user", "content": case["prompt"]}]
                prompt = guided_prompt(raw_prompt)
                guidance_digest = hashlib.sha256(json.dumps(prompt, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                capture = {"case_id": case["id"], "surface": "april", "input_sha256": input_fingerprint(case),
                    "model": model, "effort": options["effort"], "memory": "off", "tools": [], "mode": "text_only",
                    "guidance_sha256": guidance_digest, "status": "running", "response": "", "evidence": [], "human_review": {}}
                with self.guard:
                    current()
                    running.activity = "Evaluating " + str(index + 1) + "/" + str(len(rows)) + " · " + case["id"]
                    mid, _ = store.start(owner, running.chat_id, "Evaluation case: " + case["id"] + "\n\n" + case["prompt"])
                pieces, started = [], time.monotonic()
                def delta(value):
                    current()
                    pieces.append(value)
                    store.save(owner, running.chat_id, mid, "".join(pieces), "streaming")
                try:
                    async with asyncio.timeout(180):
                        await stream(self.account, model, prompt, delta, options=options)
                    current()
                    capture["status"] = "complete"
                except asyncio.CancelledError:
                    capture["status"] = "stopped"
                    raise
                except Exception:
                    capture["status"] = "failed"
                    raise
                finally:
                    capture["response"] = "".join(pieces)
                    capture["elapsed_seconds"] = round(time.monotonic() - started, 3)
                    store.save(owner, running.chat_id, mid, capture["response"], capture["status"])
                    evaluation.capture(owner, ident, capture)
        try:
            asyncio.run(execute())
            state = "complete"
        except asyncio.CancelledError:
            state, error = "stopped", "Stopped before all selected cases completed. Captured partial responses remain incomplete."
        except TimeoutError:
            error = "A case exceeded three minutes. Completed captures were retained; no request was retried."
        except ChatError as exc:
            error = str(exc)[:1000]
        except Exception:
            error = "A response case did not complete. Check account availability and the captured result before another explicit run."
        finally:
            with self.guard:
                running.accepting_input = False
                running.loop = running.task = None
                try:
                    evaluation.finish(owner, ident, state, error)
                except Exception:
                    state, error = "failed", "The final evaluation status could not be saved. Review the retained captures before retrying."
                self.tasks.finish(running, state, error)
                self.busy = bool(self.tasks.active())

    def desktop_comparison(self, identifiers, operation="coverage"):
        """Local comparison only. No model call, external read or automatic replay."""
        from desktop_evaluation import combine, missing_template

        def action():
            if operation not in ("coverage", "template", "save"):
                raise ChatError("Unknown comparison operation.")
            owner = self._require()
            runs = self._evaluation_store()
            rows, records, coverage, sources = combine(runs, owner, identifiers)
            if self._require() != owner or self.store is not runs.store:
                raise ChatError("The signed-in account changed.")
            if operation == "coverage":
                return coverage
            if operation == "template":
                data = missing_template(rows, coverage)
                path = self._pick("SAVE", save_filename="april-missing-captures.jsonl")
                if path is None:
                    return False
                if self._require() != owner or self.store is not runs.store:
                    raise ChatError("The account changed. Export the checklist again.")
                return {"saved": bool(self._save_bytes(path, data))}
            if not records:
                raise ChatError("Select runs with complete matching captures first.")
            chat_id = self.store.create(owner)
            self.store.rename(owner, chat_id, "Non-voice comparison · " + time.strftime("%Y-%m-%d %H:%M"))
            ident = runs.begin(owner, chat_id, rows, {"sources": sources, "coverage": coverage},
                               source="desktop_comparison", records=records)
            return {"id": ident, "chat_id": chat_id, "coverage": coverage}
        return self._action(action)

    def import_response_evaluation(self):
        def action():
            owner = self._require()
            path = self._pick("OPEN", file_types=("Response captures (*.jsonl)",), allow_multiple=False)
            if path is None:
                return False
            try:
                records = read_records(path)
                rows = cases()
                from response_evaluation import evaluate
                evaluate(rows, records)
            except (OSError, ValueError) as exc:
                raise ChatError("Could not import response captures: " + str(exc)) from None
            if not records:
                raise ChatError("The capture file is empty.")
            known = {record["case_id"] for record in records}
            rows = [row for row in rows if row["id"] in known]
            if not self._confirm_native("Import captured responses?", str(len(records)) + " captured APRIL/ChatGPT responses will be stored locally in this account. The file's model settings, evidence and review notes are evaluator-supplied claims, not independently verified."):
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Import the captures again.")
            chat_id = self.store.create(owner)
            self.store.rename(owner, chat_id, "Imported response evaluation")
            ident = self._evaluation_store().begin(owner, chat_id, rows, {}, source="imported", records=records)
            return {"id": ident, "chat_id": chat_id}
        return self._action(action)

    def export_response_evaluation(self, ident, kind="captures", baseline=None):
        def action():
            owner = self._require()
            if kind not in {"captures", "markdown", "json"}:
                raise ChatError("Choose captures, Markdown or JSON.")
            result = self._evaluation_store().report(owner, ident, baseline)
            if kind == "captures":
                text = "\n".join(json.dumps(record, ensure_ascii=False) for record in result["run"]["captures"]) + "\n"
                extension = "jsonl"
            elif kind == "markdown":
                text, extension = markdown_report(result["report"]), "md"
            else:
                text, extension = json.dumps(result["report"], ensure_ascii=False, indent=2) + "\n", "json"
            path = self._pick("SAVE", save_filename="april-response-evaluation." + extension)
            if path is None:
                return False
            if self._require() != owner:
                raise ChatError("The account changed. Export the current account's run instead.")
            return self._save_bytes(path, text.encode("utf-8"))
        return self._action(action, allow_during_work=True)

    def save_response_review(self, ident, case_id, surface, note):
        return self._action(lambda: self._evaluation_store().review(self._require(), ident, case_id, surface, note))
