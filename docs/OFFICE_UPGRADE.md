# Workbook tools and the LaTeX editor

## Work in Excel

Follow [Office setup](CONNECTED_WORKSPACE.md) to configure your own HTTPS worker and sideload the task pane. Add up to 12 non-overlapping rectangles across worksheets. Each range can contain 1,000 cells. The combined limit is 2,500 cells and 12,000 characters of selection data. Inspect the addresses, values and formula triples before sending them. Each triple gives the relative row, column and formula. Range and cell indices start at zero.

A draft may contain up to 250 operations within 24,000 characters. You can paste a draft directly to keep the data local. Each range supports one chart. Numeric criteria work with COUNTIF, SUMIF and AVERAGEIF over one rectangle. The following draft computes the median of the first five values and the sum of positive values in the same column.

```json
[
  {"range":0,"cell":[5,0],"aggregate":"MEDIAN","from":[0,0],"to":[4,0]},
  {"range":0,"cell":[6,0],"aggregate":"SUMIF","from":[0,0],"to":[4,0],"operator":">","threshold":0}
]
```

Other supported aggregates include SUM, AVERAGE, COUNT, COUNTA, MIN, MAX, PRODUCT, STDEV, VAR and SUMSQ. The planner rejects formula strings, references outside the reviewed rectangle and references to the current or later rows.

For **Local profit sensitivity**, place unit price, quantity and unit cost in the first three cells across range 0. Enter a percentage step up to 50 and calculate. The central cell uses your inputs. Adjacent columns vary price and rows vary quantity. Results use unrounded inputs and show up to four decimal places. To save the table, add a blank 6 × 6 rectangle as range 1 and prepare a draft. This writes a snapshot of the calculated values after review.

## Install the Google Sheets sidebar

Use a private spreadsheet whose script you control. Other editors of a shared spreadsheet can change its bound script. Configure the independent Office key described in [Office setup](CONNECTED_WORKSPACE.md). Never paste desktop or general worker credentials into Sheets.

1. Generate the project locally from the checkout, substituting your own HTTPS worker origin and a new output directory.

   ```sh
   python3 office_pane.py --sheets https://worker.example.org ./sheets-output
   ```

2. In Sheets, open **Extensions → Apps Script**. Enable manifest visibility under Project Settings. Replace the generated project's matching files with the contents of Code.gs, Planner.gs, Sidebar.html and appsscript.json from the output directory. Add a script named Planner and an HTML file named Sidebar if absent.
3. Save and reload the spreadsheet. Under **APRIL**, choose **Set Office key**. Review the current-spreadsheet, sidebar and external-request permissions. Enter the key privately. It is visible during entry and stored in your user properties. Remove it via the APRIL menu before sharing the spreadsheet. Revoke it at the worker if necessary.
4. Select one unmerged rectangle of up to 1,000 cells. Choose **APRIL → Review range**, read the selection and check the displayed data. A manual JSON draft needs no worker request. Sending an instruction shares the selection and prompt with the configured worker and its model. The worker retains this job.
5. Check the draft, edit it as needed and review the operations in the Sheets confirmation dialog. Sheets uses the same planner as Excel. Both hosts recheck reviewed cells before changes. Concurrent workbook edits can still race writes, and a failed operation can leave partial changes. Save a copy first and inspect the workbook before retrying.

This is a bound Apps Script project installed by the spreadsheet owner. Regenerate and reinstall after planner updates.

## Write an article in APRIL

Open **Documents → Edit LaTeX**. Starting with an empty document opens an example. Edit the source, page through the live PDF preview, then save a PDF or TeX file using the native save dialog. Choose **Use source in document** and **Save document** to keep a revision in this conversation.

The editor compiles a bounded subset locally with ReportLab. No TeX process, package installer or external input reader runs. Use the article class, title, author, maketitle, section, subsection, textbf, textit, emph, newpage, inline dollar-delimited math and single-line display equations. Use separate lines for the preamble, environment boundaries, headings and display equations. Use blank lines between paragraphs. Scripts, common Greek symbols, fractions and square roots are supported. Fractions use a slash, headings are unnumbered and font coverage is limited. Layout can differ from TeX. Unsupported commands produce errors. Limits are 32,000 characters, 1,000 lines and 40 pages.

## Offline checks

Run `python3 -m unittest tests.test_office_upgrade tests.test_office_upgrade_ui` after installing the normal test dependencies. The tests use mocked host APIs and generated PDF bytes. Validate Office.js, Sheets permissions, worker connectivity and macOS rendering separately in the intended environment.
