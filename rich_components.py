"""Interactive response schemas rendered with fixed markup and trusted handlers."""
import json
import re
from html import escape

from artifact_schema import table
from artifacts import ArtifactError, clean


def _text(value, maximum=500):
    return clean(value, maximum)


def render(kind, data):
    if not isinstance(data, dict):
        raise ArtifactError("A component needs a data object.")
    if kind in {"april-table", "april-comparison"}:
        if set(data)-{"title", "headers", "rows", "description"}:
            raise ArtifactError("Unknown table component fields.")
        spec = table(data, max_rows=300, max_columns=12)
        title, description = _text(data.get("title", "Table"), 160), _text(data.get("description", ""), 2000)
        headers = ''.join('<th><button type="button" class="table-sort" data-column="'+str(i)+'">'+escape(header)+'</button></th>' for i,header in enumerate(spec["headers"]))
        rows = ''.join('<tr>'+''.join('<td>'+escape("" if value is None else str(value))+'</td>' for value in row)+'</tr>' for row in spec["rows"])
        return ('<section class="rich-card interactive-table"><strong>'+escape(title)+'</strong><p>'+escape(description)+'</p>'
                '<label>Filter rows <input class="table-filter" type="search" maxlength="200" aria-label="Filter rows"></label>'
                '<div class="table-scroll"><table><thead><tr>'+headers+'</tr></thead><tbody>'+rows+'</tbody></table></div>'
                '<output class="table-count">'+str(len(spec["rows"]))+' rows</output></section>')
    if kind == "april-quiz":
        if set(data) != {"title", "questions"} or not isinstance(data["questions"], list) or not 1 <= len(data["questions"]) <= 12:
            raise ArtifactError("Quizzes support one to twelve questions.")
        title = _text(data["title"], 160)
        output = ['<section class="rich-card interactive-quiz"><strong>'+escape(title)+'</strong>']
        for index, question in enumerate(data["questions"]):
            if not isinstance(question, dict) or set(question)-{"question", "options", "answer", "explanation"}:
                raise ArtifactError("Invalid quiz question fields.")
            options, answer = question.get("options"), question.get("answer")
            if not isinstance(options, list) or not 2 <= len(options) <= 6 or type(answer) is not int or not 0 <= answer < len(options):
                raise ArtifactError("Quiz answers must identify an available option.")
            question_text = _text(question.get("question", ""), 2000)
            explanation = _text(question.get("explanation", ""), 2000)
            # Radio names are assigned unique names by trusted page code after insertion.
            output.append('<fieldset data-answer="'+str(answer)+'"><legend>'+str(index+1)+'. '+escape(question_text)+'</legend>')
            for number, option in enumerate(options):
                output.append('<label><input type="radio" data-option="'+str(number)+'"> '+escape(_text(option, 1000))+'</label>')
            output.append('<output class="quiz-result"></output><p class="quiz-explanation" hidden>'+escape(explanation)+'</p></fieldset>')
        output.append('<button type="button" class="quiz-check">Check answers</button><output class="quiz-score"></output></section>')
        return ''.join(output)
    if kind == "april-form":
        if set(data)-{"title", "fields", "submit_label"} or not isinstance(data.get("fields"), list) or not 1 <= len(data["fields"]) <= 20:
            raise ArtifactError("Forms support one to twenty fields.")
        title = _text(data.get("title", "Questions"), 160)
        output = ['<section class="rich-card interactive-form" data-title="'+escape(title, quote=True)+'"><strong>'+escape(title)+'</strong>']
        names = set()
        for field in data["fields"]:
            if not isinstance(field, dict) or set(field)-{"id", "label", "type", "required", "options"}:
                raise ArtifactError("Invalid form field.")
            ident, kind = field.get("id"), field.get("type", "text")
            required = field.get("required", False)
            if not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,39}", ident) or ident in names or type(required) is not bool:
                raise ArtifactError("Form fields need unique ordinary names.")
            names.add(ident)
            label = _text(field.get("label", ""), 300)
            if re.search(r"password|passcode|one[ _-]?time[ _-]?(?:code|password)|api[ _-]?key|(?:access|refresh)[ _-]?token|private[ _-]?key|credit[ _-]?card|\bcvv\b", ident+" "+label, re.I):
                raise ArtifactError("Credentials and payment details do not belong in response forms.")
            attrs = ' data-label="'+escape(label, quote=True)+'" data-field="'+ident+'"'+(' required' if required else '')
            output.append('<label>'+escape(label)+(' *' if required else ''))
            if kind in {"text", "number", "date"}:
                if "options" in field:
                    raise ArtifactError("Only select fields have options.")
                output.append('<input type="'+kind+'" maxlength="2000"'+attrs+(' step="any"' if kind == "number" else '')+'>')
            elif kind == "textarea":
                if "options" in field:
                    raise ArtifactError("Only select fields have options.")
                output.append('<textarea rows="3" maxlength="8000"'+attrs+'></textarea>')
            elif kind in {"select", "multi_select"}:
                options = field.get("options")
                if not isinstance(options, list) or not 1 <= len(options) <= 30:
                    raise ArtifactError("Select fields need one to thirty options.")
                labels = [_text(option,300) for option in options]
                if kind == "multi_select" and (any(not option.strip() for option in labels) or len(set(labels)) != len(labels)):
                    raise ArtifactError("Multiple-choice options need distinct nonempty labels.")
                start = '<select'+attrs+(' multiple size="'+str(min(6,len(labels)))+'">' if kind == "multi_select" else '><option value="">Choose…</option>')
                output.append(start+''.join('<option>'+escape(option)+'</option>' for option in labels)+'</select>')
                if kind == "multi_select":
                    output.append('<span class="caption">Select one or more options (Command-click).</span>')
            else:
                raise ArtifactError("Unsupported form input type.")
            output.append('</label>')
        output.append('<p class="caption">Answers are added to your message for review. Nothing is sent automatically.</p><button type="button" class="form-use">'+escape(_text(data.get("submit_label", "Use answers"), 60))+'</button><output class="form-result"></output></section>')
        return ''.join(output)
    return None
