# Browser controls and developer measurements

## Navigate an existing Chrome or Edge tab

Follow [side chat setup](DESKTOP_DELIVERY.md#chrome-or-edge-side-chat-on-the-same-mac). Reload the unpacked extension after updating. On a trusted HTTPS page, open APRIL from the toolbar. Expand **Navigate this tab**, choose **Find actions**, select one action and choose **Review tab action**. Confirm the origin, action and any button label and coordinates in APRIL on your Mac.

Version 1.2 examines up to 300 buttons, inputs and dropdowns in the active top-level document and offers up to 30 matches plus scrolling. You can click ordinary navigation buttons such as **Next** or **Show more**, switch between supported section tabs such as **Overview** and **Checks**, and make one reviewed field change. Reload the extension and update the Mac app together.

### Get help on an existing signed-in tab

1. On a trusted site, click **Find actions**. Choose **Use controls as chat context** to replace the excerpt with a draft list of supported actions, labels and filter choices. Review that list and edit the question. For example, ask APRIL to suggest a short search phrase for a release issue.
2. Select **Review in APRIL**, approve the request on your Mac and use **Check reply**. The extension asks separately before displaying the answer. No question, excerpt or reply grants control of the tab.
3. Scan again. Select a supported empty search, filter, subject or title field. Type a draft or choose **Copy last reply to field draft** if the answer is one short line from the same site. Review and edit the text. For a sorting or filtering dropdown, choose the visible option instead.
4. Click **Review tab action**. Check the site, label, coordinates and exact value before approving on your Mac. Confirm the result on the site. APRIL never clicks a submit button or presses Enter in this workflow. A site can still process a change immediately or save it to your account.

Text entries are limited to 180 characters. Keep private details, passwords, payment data and codes out of drafts. The extension excludes prefilled text fields, unknown labels, hidden or obstructed controls, embedded frames, links, cross-origin form targets and pages with detected password or payment fields. It keeps existing values, option identifiers, URL paths and form metadata out of the control list. Controls use a fixed English vocabulary. Sites with custom controls, translated labels or ambiguous fields may require manual changes. A label cannot prove what a site will do.

The extension checks the same active tab, document, URL, element and bounds before issuing one action. A review expires one minute after scanning. If the page changes or the result is uncertain, check the tab before scanning again. No model reply triggers an action. No new extension permissions are needed.

## Inspect a local app

Enable localhost access in APRIL’s local Browser. In Studio, open **Developer tools**, enter the running local server URL without a query or fragment and choose **Open local app**. Approve inspection and the site. After interacting with the page, use **Inspect local tab** to sample again. For an isolated preview, use **Inspect preview**.

- Layout shows up to 35 visible elements among the first 500, with indentation for DOM depth, dimensions, position, computed display, font size, padding and horizontal overflow. All layout measurements use CSS pixels.
- The local tab also gets a half-second CPU sample. The busiest script locations appear by numeric script ID, line and column. An idle page may yield no script samples.
- The last 80 events include console severity and source position, exception categories and request method, resource type, status and time to first byte when available.

These measurements stay in the current session. Reports omit page text, attributes, URLs, function names, console arguments, headers and request bodies. The panel accepts no JavaScript or inspector commands.
