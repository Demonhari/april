# Browser controls and developer measurements

## Navigate an existing Chrome or Edge tab

Follow [side chat setup](DESKTOP_DELIVERY.md#chrome-or-edge-side-chat-on-the-same-mac). Reload the unpacked extension after updating. On a trusted HTTPS page, open APRIL from the toolbar. Expand **Navigate this tab**, choose **Find actions**, select one action and choose **Review tab action**. Confirm the origin, action and any button label and coordinates in APRIL on your Mac.

You can scroll one screen or activate a visible, unobstructed, plain text navigation button such as **Next**, **Menu** or **Show more**. The extension considers the first 200 buttons and offers at most 20 matches. It excludes form controls in forms, links, editable content and pages with detected password or payment fields. The site defines the effect of a click. Even a navigation label can disguise a change to a signed-in account. Deny any action you cannot verify.

The extension checks the same active tab, document, URL, element and bounds before issuing one action. A review expires after one minute. If the page changes or the result is uncertain, check the tab before scanning again. No model reply triggers an action. No new extension permissions are needed.

## Inspect a local app

Enable localhost access in APRIL’s local Browser. In Studio, open **Developer tools**, enter the running local server URL without a query or fragment and choose **Open local app**. Approve inspection and the site. After interacting with the page, use **Inspect local tab** to sample again. For an isolated preview, use **Inspect preview**.

- Layout shows up to 35 visible elements among the first 500, with indentation for DOM depth, dimensions, position, computed display, font size, padding and horizontal overflow. All layout measurements use CSS pixels.
- The local tab also gets a half-second CPU sample. The busiest script locations appear by numeric script ID, line and column. An idle page may yield no script samples.
- The last 80 events include console severity and source position, exception categories and request method, resource type, status and time to first byte when available.

These measurements stay in the current session. Reports omit page text, attributes, URLs, function names, console arguments, headers and request bodies. The panel accepts no JavaScript or inspector commands.
