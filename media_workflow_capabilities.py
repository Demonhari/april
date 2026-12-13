"""Native controls for image iteration, rendered exports and explicit profile transfer."""
import base64
import json
import os
import stat
import uuid

from attachments import attachment_size, metadata, MAX_FILES, MAX_REQUEST_BYTES
from chat import ChatError
from media import SIZES, QUALITIES, BACKGROUNDS

MEDIA_WORKFLOW_INSTRUCTIONS = """
For images.generate use gpt-image-2.6-sunburst by default. For a looping GIF use images.animate.
Images can list_generated and inspect_generated in this conversation. For a follow-up edit,
reuse the saved image_id in generate.generated_image_ids; do not require an export/reupload.
If the current message includes an owner-prepared visual edit ID, use images.apply_visual_edit
with that exact ID, the user's changes and the selected image model. The native service owns
the mask and sketch references; ordinary generate does not apply those marked regions.
Image settings size/quality/background use 'default' unless requested otherwise.
Office edit proposals support structural changes in addition to exact replacements:
DOCX {operation:'replace_phrase',paragraph:1,expected:'Exact unique words',replacement:'New wording'} spans ordinary runs, using the first matched style.
PPTX {operation:'distribute_text',slide:1,expected_title:'Exact title',texts:['First','Middle','Last'],axis:'horizontal'} spaces boxes equally horizontally or vertically.
DOCX {operation:'replace_run',paragraph:1,run:2,expected:'Current',replacement:'Updated'} preserves styling.
XLSX {operation:'data_bar',sheet:'Sheet1',range:'B2:B8',color:'157F99'} requires numeric cells.
PPTX {operation:'align_text',slide:1,expected_title:'Exact title',texts:['Anchor','Second box'],edge:'left'} aligns to the first box.
DOCX {operation:'table_cell',table:1,row:2,column:1,expected:'Old',replacement:'New'} for a simple single-run cell,
{operation:'append_blocks',blocks:[...]}, {operation:'insert_blocks',after_text:'exact paragraph',blocks:[...]},
{operation:'paragraph_style',text:'exact paragraph',style:'Heading 1',expected_occurrences:1}.
XLSX {operation:'color_scale',sheet:'Sheet1',range:'B2:B8',low:'EEF4FA',high:'1256A0'} for numeric values,
{operation:'worksheet_layout',sheet:'Sheet1',columns:3,layout:{column_widths:[20,18,18],freeze_panes:'A2',autofilter:true}},
{operation:'add_sheet',sheet:'New',rows:[[...]]},
{operation:'append_rows',sheet:'Sheet1',expected_rows:3,rows:[[...]]},
{operation:'format_range',sheet:'Sheet1',range:'A1:C4',number_format:'0.00',bold:false}.
PPTX {operation:'position_text',slide:1,expected_title:'Exact title',text:'Unique text',box:[8,25,84,45]} in slide percentages left/top/width/height,
{operation:'reorder_slides',order:[2,1,3]},
{operation:'slide_notes',slide:1,expected_title:'Exact title',text:'notes'},
{operation:'delete_slide',slide:2,expected_title:'Exact title'},
{operation:'append_slide',title:'Next steps',bullets:['One'],notes:''}.
Use JSON double quotes in actual april-file-edit blocks. These remain reviewed edited copies.
Do not claim an exported layout was visually checked without actual rendered-page evidence.
"""


class MediaWorkflowMixin:
    def _init_media_workflows(self):
        self._artifact_layout_review = None
        self._profile_import_review = None
        self._image_editor = None

    def _reset_media_workflows(self):
        self._artifact_layout_review = None
        self._profile_import_review = None
        self._image_editor = None
        if hasattr(self, "images"):
            self.images.clear_visual_edits()

    def _media_workflow_state(self):
        from artifact_review import availability
        return {"image_preferences":self.images.preferences(self.owner) if self.owner else None,
                "image_options":{"sizes":list(SIZES),"qualities":list(QUALITIES),"backgrounds":list(BACKGROUNDS)},
                "artifact_rendering":availability()}

    def save_named_reference(self, chat_id, ident, name):
        def action():
            owner = self._require()
            if self._chat_store(owner,chat_id) is not self.store:
                raise ChatError("Choose a saved conversation.")
            if (not isinstance(name,str) or not 1 <= len(name.strip()) <= 60 or
                    not all(c.isalnum() or c in " _-" for c in name)):
                raise ChatError("Name your reference with letters, numbers, spaces, underscores or hyphens.")
            row = self.images.attachment(owner,chat_id,ident)
            row["name"] = name.strip()+"."+row["name"].rsplit(".",1)[1]
            if self.owner != owner:
                raise ChatError("The account changed. Choose the image again.")
            return self.store.library_add(owner,[row])[0]
        return self._action(action)

    def image_preferences(self):
        return self._action(lambda:self.images.preferences(self._require()))

    def save_image_preferences(self,settings):
        return self._action(lambda:self.images.set_preferences(self._require(),settings))

    def attach_generated_image(self,chat_id,ident):
        def action():
            owner=self._require()
            # Resolving through Images enforces both the current owner and chat.
            row=self.images.attachment(owner,chat_id,ident)
            combined=[*self.pending_files,row]
            if len(combined)>MAX_FILES or attachment_size(combined)>MAX_REQUEST_BYTES:
                raise ChatError("Remove an attachment before reusing this generated image.")
            self.pending_files=combined
            return metadata(combined)
        return self._action(action)

    def open_image_editor(self, chat_id, image_id=None, blank=False):
        def action():
            owner = self._require()
            self.store._require(owner, chat_id)
            if type(blank) is not bool or blank and image_id is not None:
                raise ChatError("Choose either an image or a new sketch.")
            from image_editing import canonical_image, image_bytes
            if image_id is not None:
                source = self.images.image(owner, image_id, chat_id)["data"]
            elif blank:
                source = None
            else:
                from attachments import prepare_file
                path = self._pick("OPEN", file_types=("Images (*.png;*.jpg;*.jpeg;*.webp)",))
                if path is None:
                    return False
                source = image_bytes(prepare_file(path))
            native = canonical_image(source)
            ident = str(uuid.uuid4())
            self._image_editor = {"owner":owner,"chat_id":chat_id,"id":ident,"blank":blank,
                                  "saved_image_id":image_id, **native}
            return {"id":ident,"width":native["width"],"height":native["height"],"blank":blank,
                    "data_url":"data:image/png;base64,"+base64.b64encode(native["data"]).decode("ascii")}
        return self._action(action)

    def prepare_image_edit(self, chat_id, editor_id, marks):
        def action():
            owner = self._require()
            source = self._image_editor
            if not source or source["id"] != editor_id or source["owner"] != owner or source["chat_id"] != chat_id:
                raise ChatError("Open the image editor again in this conversation.")
            prepared = self.images.prepare_visual_edit(owner, chat_id, source["data"], marks,
                blank=source["blank"], saved_image_id=source["saved_image_id"])
            instructions = ("Owner-prepared visual edit ID: " + prepared["edit_id"] +
                ". Use images.apply_visual_edit with this exact ID for the requested image change. "
                "The native service supplies the matching source, PNG mask and sketch references after billing approval.\n" + prepared["comments"])
            note = {"name":"image-edit-instructions.txt","size":len(instructions.encode("utf-8")),
                    "part":{"type":"input_text","text":instructions}}
            combined = [*self.pending_files, *prepared["references"], note]
            if len(combined) > MAX_FILES or attachment_size(combined) > MAX_REQUEST_BYTES:
                with self.store.lock:
                    self.images._prepared_edits.pop(prepared["edit_id"], None)
                raise ChatError("Remove other attachments before adding this image edit.")
            self.pending_files = combined
            self._image_editor = None
            return {"files":metadata(combined),"has_mask":prepared["has_mask"],"has_sketch":prepared["has_sketch"]}
        return self._action(action)

    def preview_exported_artifact(self,spec,chat_id=None,message_id=None,pages=None):
        def action():
            owner=self._require()
            from artifact_review import preview_export
            assets=list(self.pending_files)
            if chat_id:
                selected=self._chat_store(owner,chat_id)
                rows=selected.messages(owner,chat_id)
                if message_id is not None and not any(row["id"]==message_id and row["role"]=="assistant" and row["status"]=="complete" for row in rows):
                    raise ChatError("Choose a completed response in the selected conversation.")
                candidates=[row for row in rows if row["role"]=="user" and (message_id is None or row["id"]<message_id)]
                if candidates:
                    assets=selected._files(candidates[-1]["id"])
            result=preview_export(spec,assets,pages)
            ident=str(uuid.uuid4())
            self._artifact_layout_review={"owner":owner,"id":ident,**result}
            return {"id":ident,**result}
        return self._action(action)

    def attach_artifact_preview(self,ident,pages):
        def action():
            owner=self._require()
            review=self._artifact_layout_review
            if not review or review["owner"]!=owner or review["id"]!=ident:
                raise ChatError("Render the artifact again before attaching its pages.")
            if not isinstance(pages,list) or not 1<=len(pages)<=MAX_FILES or any(type(n) is not int for n in pages) or len(set(pages))!=len(pages):
                raise ChatError("Select one to five rendered pages.")
            rows={row["number"]:row for row in review["pages"]}
            if set(pages)-set(rows):
                raise ChatError("A selected page was not rendered in this preview.")
            files=[]
            for number in pages:
                url=rows[number]["data_url"]
                files.append({"name":"artifact-page-"+str(number)+".jpg","size":len(base64.b64decode(url.split(",",1)[1])),
                              "part":{"type":"input_image","image_url":url}})
            combined=[*self.pending_files,*files]
            if len(combined)>MAX_FILES or attachment_size(combined)>MAX_REQUEST_BYTES:
                raise ChatError("Choose fewer preview pages or remove other attachments.")
            self.pending_files=combined
            return metadata(combined)
        return self._action(action)

    def export_account_profile(self):
        def action():
            owner=self._require()
            from native_secrets import secret_prompt
            from profile_backup import export_profile
            password=secret_prompt("Encrypt account profile","This optional backup contains approved memories, reusable skills, custom instructions and appearance preferences. It excludes credentials, tool permissions, chats and schedules. Enter a passphrase of at least twelve characters.")
            if not password:
                return False
            data=export_profile(self.store,owner,password)
            path=self._pick("SAVE",save_filename="april-account.april-profile")
            if path is None:
                return False
            if path.suffix!=".april-profile":
                path=path.with_name(path.name+".april-profile")
            return self._save_bytes(path,data)
        return self._action(action)

    def review_account_profile(self):
        def action():
            owner=self._require()
            self._profile_import_review=None
            from native_secrets import secret_prompt
            from profile_backup import read_profile,fingerprint,MAX_BYTES
            path=self._pick("OPEN",allow_multiple=False)
            if path is None:
                return False
            fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
            with os.fdopen(fd,"rb") as stream:
                info=os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES+100:
                    raise ChatError("Choose an ordinary APRIL profile backup within 8 MiB.")
                data=stream.read(MAX_BYTES+101)
            password=secret_prompt("Open encrypted account profile","Enter its passphrase. Profile backups restore only to the same verified account. You will review the content before any change.")
            if not password:
                return False
            payload=read_profile(data,password,owner)
            ident=str(uuid.uuid4())
            self._profile_import_review={"id":ident,"owner":owner,"payload":payload,"fingerprint":fingerprint(self.store,owner)}
            return {"id":ident,"content":{key:payload[key] for key in ("preferences","memories","skills")},
                "note":"Empty local preferences are filled. Existing conflicting preferences are retained for review; conflicting memories become suggestions. Skills are separate copies and never selected automatically. Credentials and permissions are not imported."}
        return self._action(action)

    def apply_account_profile(self,ident):
        def action():
            owner=self._require()
            review=self._profile_import_review
            self._profile_import_review=None
            if not review or review["owner"]!=owner or review["id"]!=ident:
                raise ChatError("Review the account profile again before restoring it.")
            payload=review["payload"]
            if not self._confirm_native("Merge reviewed account profile?",
                "Merge the profile content shown in APRIL: "+str(len(payload["memories"]))+" memories and "+str(len(payload["skills"]))+
                " reusable skills, plus custom instructions and appearance. Existing conflicts are preserved. No provider connection, permission or automatic task is imported."):
                return False
            if self.owner!=owner:
                raise ChatError("The account changed during profile review.")
            from profile_backup import apply_profile
            result=apply_profile(self.store,owner,payload,review["fingerprint"])
            self._capability_cache.clear()
            return result
        return self._action(action)

    def profile_import_conflicts(self):
        from profile_backup import conflicts
        return self._action(lambda:conflicts(self.store,self._require()))
