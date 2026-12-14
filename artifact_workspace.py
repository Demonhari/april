"""Native page-feedback preparation and large selected-CSV workbook review."""
import secrets
import time
from pathlib import Path

from artifacts import ArtifactError
from attachments import attachment_size,metadata,MAX_FILES,MAX_REQUEST_BYTES


class ArtifactWorkspaceMixin:
    def _init_artifact_workspace(self):
        self._csv_workbooks={}

    def _reset_artifact_workspace(self):
        self._csv_workbooks={}

    def prepare_artifact_feedback(self,chat_id,review_id,regions,instruction):
        def action():
            from artifact_quality import prepare_feedback,reviewed_file
            owner=self._require();store=self._chat_store(owner,chat_id);store._require(owner,chat_id)
            result=prepare_feedback(owner,chat_id,review_id,regions,instruction)
            if self._require()!=owner:raise ArtifactError("The account changed. Prepare this revision again.")
            store._require(owner,chat_id)
            if reviewed_file(owner,chat_id,review_id)["sha256"]!=result["sha256"]:
                raise ArtifactError("The reviewed file changed. Prepare feedback again.")
            scoped=[{**item,"artifact_review_chat_id":chat_id} for item in result["attachments"]]
            combined=[*self.pending_files,*scoped]
            if len(combined)>MAX_FILES or attachment_size(combined)>MAX_REQUEST_BYTES:
                raise ArtifactError("Remove other attachments or select fewer pages before preparing feedback.")
            self.pending_files=combined
            return {key:value for key,value in result.items() if key!="attachments"}|{"files":metadata(combined)}
        return self._action(action)

    def prepare_csv_workbook(self,chat_id,delimiter=",",infer_numbers=True):
        def action():
            from csv_workbook import read_selected,create_workbook
            owner=self._require();store=self._chat_store(owner,chat_id);store._require(owner,chat_id)
            path=self._pick("OPEN",file_types=("CSV / TSV (*.csv;*.tsv)",))
            if path is None:return False
            if self._require()!=owner:raise ArtifactError("The account changed. Choose the source again.")
            result=create_workbook(read_selected(path),delimiter=delimiter,infer_numbers=infer_numbers)
            if self._require()!=owner:raise ArtifactError("The account changed. Choose the source again.")
            store._require(owner,chat_id)
            now=time.monotonic();cache=getattr(self,"_csv_workbooks",{})
            cache={key:row for key,row in cache.items() if now-row["created"]<900 and row["owner"]==owner}
            # Keep bounded immutable bytes for native Save; never expose them to JS.
            while cache and (len(cache)>=2 or sum(len(row["data"]) for row in cache.values())+len(result["data"])>64*1024*1024):
                cache.pop(next(iter(cache)))
            ident=secrets.token_urlsafe(24)
            cache[ident]={**result,"owner":owner,"chat_id":chat_id,"created":now,"source_name":Path(path).name[:180]}
            self._csv_workbooks=cache
            return {key:value for key,value in result.items() if key!="data"}|{"workbook_id":ident,"source_name":Path(path).name[:180]}
        return self._action(action)

    def save_csv_workbook(self,chat_id,workbook_id):
        def action():
            owner=self._require();self._chat_store(owner,chat_id)._require(owner,chat_id)
            def current():
                row=getattr(self,"_csv_workbooks",{}).get(workbook_id)
                if not row or row["owner"]!=owner or row["chat_id"]!=chat_id or time.monotonic()-row["created"]>900:
                    raise ArtifactError("This workbook review expired or belongs to another conversation. Prepare it again.")
                return row
            row=current();name=Path(row["source_name"]).stem[:100]+".xlsx"
            path=self._pick("SAVE",save_filename=name)
            if path is None:return False
            if self._require()!=owner or current() is not row:raise ArtifactError("The workbook review changed. Prepare it again.")
            if path.suffix.lower()!=".xlsx":path=path.with_name(path.name+".xlsx")
            return self._save_bytes(path,row["data"])
        return self._action(action)

    def latex_preview(self,source,page=1):
        def action():
            from latex_article import render_page
            self._require()
            return render_page(source,page)
        return self._action(action)

    def latex_export(self,source,fmt):
        def action():
            from latex_article import compile_article
            owner=self._require()
            if fmt not in ("tex","pdf"):
                raise ArtifactError("Choose a PDF or TeX document.")
            pdf,_=compile_article(source)
            path=self._pick("SAVE",save_filename="article."+fmt)
            if path is None:return False
            if self._require()!=owner:raise ArtifactError("The account changed. Review this article again.")
            if path.suffix.lower()!="."+fmt:path=path.with_name(path.name+"."+fmt)
            return self._save_bytes(path,pdf if fmt=="pdf" else source.encode("utf-8"))
        return self._action(action)
