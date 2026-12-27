# ORYON desktop review · P4 to P5

ORYON is a laptop desktop for hosting Minecraft. Give familiar actions a predictable home, show what the computer is doing, and keep the server online when a window closes. Use solid surfaces, clear type, restrained motion and ORYON artwork. Keep ordinary controls usable offline.

## What changed in 0.5.2

The ORYON OS menu at the top left has Applications, System Settings, Software Update, System Monitor and session actions. Ctrl+Space still opens search. Restart and Shut Down are also available directly from System Settings → Power, with distinct icons, keyboard focus and Cancel as the default. Search for “reboot” or “shutdown” in Settings. System Settings and Server Manager remain separate.

P3 can deny the desktop permission to request power changes. The fallback opens a terminal for the existing system authorization prompt. The desktop never receives the password. When servers are running, ORYON checks authorization and locks the existing server operations before it sends stop commands. A changed server list, unavailable status, a competing lock, another account or a blocking shutdown inhibitor cancels the operation. The final request uses [systemd-logind](https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.login1.html) with inhibitor checks enabled. A late failure or an expired credential can leave some servers stopped. Inspect Server Manager before retrying.

## Priorities for the next desktop releases

The following are proposals. Each row pairs a familiar interaction with an ORYON task and a check for completion.

| Priority and reference | What P4 does today | Recommended change and acceptance check |
| --- | --- | --- |
| 1 · [Keyboard access](https://support.apple.com/en-gb/guide/mac-help/mchlc06d1059/27/mac/27) | Larger text, reduced motion, shortcuts and partial accessible names exist. Custom widgets still need an audit. | Collect accessibility settings together. Give every icon a name, role, state, focus outline and text equivalent. Test connecting Wi-Fi, opening a server, reading a failure and cancelling a restart with keyboard only, large text and a screen reader. Offer high contrast and optional spoken feedback. |
| 2 · [Control Center](https://support.apple.com/guide/mac-help/desktop-menu-bar-and-dock-mchlws12345m2/mac) | Top bar mostly opens Settings pages. Hardware buttons already show feedback. | Put volume, brightness, mute and active network in one small panel. Keep each value in sync with its hardware key. Show a clear reason when a driver is missing or authorization fails. Each row links to its Settings page. Close with Escape and return focus. |
| 3 · [Desktop and Dock](https://support.apple.com/en-md/guide/mac-help/mchlp1119/mac) and [Mission Control](https://support.apple.com/en-mt/guide/mac-help/mh35798/mac) | The manager is part of the shell. Settings is a separate window. Files, Browser and Terminal launch externally. | Track real windows through the compositor. Clicking a running app should focus or restore it. Offer keyboard switching, half-screen tiling and an on-demand overview with a text list alternative. Closing a window must leave Java running. Show server status separately from window visibility. |
| 4 · [Notification Center](https://support.apple.com/guide/mac-help/get-notifications-mchl2fb1258f/mac) and [Focus](https://support.apple.com/en-afri/guide/mac-help/mchl613dc43f/mac) | Clock opens the control menu. Update and server feedback is scattered. | Clock opens recent activity. Group repeated failures. A server crash opens its log, a failed backup opens recovery and a storage warning opens disk usage. Quiet mode should retain critical alerts. Bound the history and exclude credentials and private console output. |
| 5 · [Spotlight actions](https://support.apple.com/en-bw/guide/mac-help/mchl4953dfeb/mac) | Ctrl+Space searches apps, settings and servers. | Search for “Survival logs”, “copy address” or “back up Survival”. Show the server name and intended effect before acting. Require explicit review for restore, deletion and power changes. Index only known actions and local server names. |
| 6 · [Menu bar](https://developer.apple.com/design/human-interface-guidelines/the-menu-bar) | The desktop has fixed manager menus. | Keep system actions stable. Show app-specific menus only where ORYON knows the active window. Restore focus after dialogs. Keep Server Preferences inside Server Manager and device settings inside System Settings. |

## Keep the laptop lightweight

- Keep the existing native desktop. Reuse system services, open panels on demand, subscribe to changes, pause hidden graphs and keep the browser closed until requested. Avoid a second desktop, background web runtime or always-on thumbnail renderer.
- Keep Files, Terminal, browser access, Settings and Server Manager. Put infrequent tools in search. Let the owner pin the apps they use. Skip bundled mail, office, media, cloud sync and unrelated widgets.
- Keep accessibility in the default interface. Let speech, magnification and other assistive services start when enabled. Never require a gesture, animation or color distinction to complete a task.
- Measure comparable cold boots on the HP laptop with the same brightness, power profile and world. Record idle memory, CPU wakeups and battery use after five minutes, then compare server tick times while opening panels. Record desktop memory separately from Java. The [roadmap](ROADMAP.md) sets a graphical target under 700 MiB. Verify on hardware before claiming it.
- Profile before rewriting components in Rust. The best first target is a measured source of delay or idle work. Keep one signed update path and rollback.

## Account follow-up

Password changes already live in System Settings. An optional four-digit local unlock PIN still needs rate limiting, recovery and a full-password fallback. Keep the login password for administration. Never use the PIN for network access or privileged commands.
