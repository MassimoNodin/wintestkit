# Save diagnostics

Use **WinTestKit: Save Diagnostics…** from the Command Palette, or choose **Save diagnostics** from an error or the setup panel. Choose what to collect and optionally describe what went wrong. Environment details are always included. The log, doctor checks and WinTestKit settings are selected by default. The current or last Spy trace is optional and may contain names, identifiers and values read from your application. Test run reports are not collected.

The extension writes a temporary folder and opens its README for review. Choose **Open folder** to inspect or edit every file. Select **Save zip…** to save the current folder contents locally, or **Discard** to delete the temporary folder. If you close the message, **Save Zip…** is still at the top right of the README: the folder is kept until you save or discard it, or close the window. If the README is still open then, it comes back with the window, and so does its button. Nothing is uploaded. Move the zip yourself only after reviewing it.

The bundle includes version and interpreter information, compatibility policy, server and inspector state, and available last failures. Selected files can include the WinTestKit log, `doctor.json`, effective VS Code settings, `settings/wintestkit-preferences.json` and WinTestKit project configuration. The doctor command does not launch the application. Files are limited to 5 MB, retaining the end when truncated.

User name, computer name, domain, home path and email addresses are replaced in every collected file. So are secrets: settings whose names resemble passwords, tokens, secrets, keys or credentials, every value in `app.env`, and, in arguments, logs, connection strings and web addresses, what follows a word such as `password`, `pwd`, `token`, `secret` or `apikey`. The README says how often each kind was hidden and what is kept, such as program paths and window titles. Collection errors are listed there too. Automatic redaction cannot identify every sensitive value: inspect the contents, including application names and paths, before sharing. Edits made during review are included as written.

A maintainer can unzip the bundle and point a coding agent at `README.md`. Start with the last failure, log errors and doctor checks.

The optional **Inspector injector log** is selected by default. It includes `%APPDATA%\Snoop\SnoopLog.txt` as `logs/snoop-injector.log`, redacted and capped at 5 MB. If absent, the summary records it as not present.
