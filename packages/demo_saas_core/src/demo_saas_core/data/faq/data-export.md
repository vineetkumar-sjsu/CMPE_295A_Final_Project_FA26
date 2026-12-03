# Exporting your data

You own your data and can export all of it at any time, on any plan, including the free read-only tier after cancellation.

**Full workspace export.** Go to **Settings → Workspace → Export**. Click **Start export**. We prepare a ZIP file containing every project as JSON, all uploaded files in their original format, and a CSV of your team members and their roles. Exports usually take a few minutes; large workspaces can take up to an hour. When the file is ready we email a download link to you. The link is valid for 7 days.

**Single project export.** Open the project, click the **⋯** menu and choose **Export project**. You can choose JSON or CSV. Single-project exports download immediately.

**Through the API.** Every object you see in the app is available through the REST API, so you can also write your own export. API calls made for exports count toward your monthly limit.

**What isn't included.** Billing history is not part of the workspace export; download invoices from Settings → Billing instead. API keys and passwords are never exported.

**Importing elsewhere.** The JSON format is documented in our developer docs and is stable across versions, so you can re-import an export into a new workspace.
