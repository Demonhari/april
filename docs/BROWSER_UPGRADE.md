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

## Connect a temporary browser over SSH

A dedicated Linux host such as Project Infinity can run a private browser. It needs a non-root account, SSH public-key access, Node.js, compatible Playwright and a working Chromium sandbox. Restrict the host’s outbound access to appropriate public sites. The host can see browser data. Use a machine and account you trust.

1. Verify the SSH host key independently and add it to your Mac’s known hosts. The connection uses the default SSH port and ignores SSH config aliases. APRIL does not forward your agent.
2. On the host, copy the current [host script](../scripts/host_browser.cjs) to `~/april-browser/host_browser.cjs`. From that directory install the Playwright version in [requirements.txt](../requirements.txt) with `npm install --save-exact playwright@1.65.2` and install Chromium with `npx playwright install chromium`. Keep the host’s loopback port 18768 private and free. No browser daemon needs to be running.
3. Open **Capabilities → Browser → Start a private browser over SSH**, enter an address such as `ssh://april@infinity` and choose **Review and start browser**. Check the host, command and mode before confirming. Leave interactive mode off on a headless host. Read-only mode is for public pages.
4. Select Browser for your message. Approve the site and review any requested interactions. Disable Browser to disconnect. The SSH process owns a temporary forward and the host closes the session after one hour. A disconnected session requires a fresh connection.

Interactive mode needs an existing private graphical desktop accessible to the SSH account. APRIL does not forward a display or install remote desktop software. If your SSH environment lacks a display, use [manual interactive hosting](REVIEW_AND_CONTINUITY.md#use-a-private-hosted-browser) from a terminal on the host desktop. The SSH start option always uses a fresh browser profile. Use the separately reviewed manual hosting option for saved sessions.

## Open a password manager during sign-in

On an approved HTTPS site, choose **Pause for password manager**. A browser task can also pause for help. During the pause, browser tools cannot inspect the page or act on it.

- On the Mac, choose **Open Apple Passwords** or **Open 1Password** for the local APRIL browser.
- In an interactive SSH browser, choose **Open 1Password** or **Open KeePassXC** for the private host desktop. This needs an installed application at `/usr/bin/1password` or `/usr/bin/keepassxc`. On a manually connected host, open your manager on the host yourself.

Check the website address in the browser and confirmation dialog. Only one launch is available per pause, for five minutes. A changed origin or closed tab blocks it. The launch opens the selected app without passing the website URL, credentials or vault data. Select and use the login yourself. Never paste passwords or codes in the conversation. Close or lock the manager, hide sensitive details, then choose **Resume browser**. APRIL requests a fresh review before inspecting the page. Closing the SSH browser does not lock a separately opened password manager.

## Test responsive previews

Open a project in Phone preview and use **Inspect preview**. A project’s first script sees the selected width even when Chromium starts the sandbox in another renderer. Layout measurements work across that renderer boundary without returning page text or weakening the frame sandbox.
