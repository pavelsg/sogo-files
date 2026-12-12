# Using Nextcloud Files in SOGo

## Connect your account

Open the Nextcloud icon in the SOGo toolbar. Choose **Connect Nextcloud**,
then **Open Nextcloud authorization**. Sign in to Nextcloud, grant access and
return to SOGo. The Files tab shows your Nextcloud internal user ID, which
can differ from your login name and email address.

The connection belongs to your primary SOGo mailbox. Changing the sender in
a draft keeps the same Nextcloud account. To switch accounts, use **Disconnect**
and connect again. If SOGo asks you to revoke an app password, open Nextcloud
security settings and revoke the old grant. Existing public links stay active
until they expire or you revoke them separately.

## Browse files

Use the sidebar in **Files** to choose a view. In a directory, folders appear
first and names sort alphabetically regardless of case. Use the breadcrumbs
to return to a parent folder.

| View | What it shows |
| --- | --- |
| All files | Files and folders accessible to the linked account |
| Personal files | Items owned by the account, excluding shared and group mounts |
| Recent | Up to 100 files and empty folders from the past 14 days, using upload and modification activity or modification dates alone on older servers |
| Favorites | Items marked as favorites in Nextcloud |
| Shares | Items shared with you, shared by you or shared by link |
| Team folders | Group folders visible to you when the Nextcloud Team folders app is enabled |
| Tags | Visible Nextcloud system tags and their items |
| Folder tree | Expandable folders for navigating multiple levels |

## Preview or download

Select a filename in **Files** or the attachment picker. Common UTF-8 text
files up to 256 KiB appear as plain text. For images, PDFs and other documents,
Nextcloud needs a preview provider for that format. Generated image previews
can be up to 4 MiB. **Download** and **Attach** use the original file even
when a preview is unavailable.

## Attach a copy

In a draft, choose **Attach from Files**, browse to the file and select
**Attach** in the list or preview. Wait for the upload to finish in the
draft's attachment list before sending. If your browser cannot add the
file automatically, download it and use SOGo's regular attachment control.

The picker shows the per-file limit. The mail server may also limit the
size of the whole message. For large files, consider sharing a link.

## Share a public link

1. In the **Files** tab, choose **Share link** for the file or folder.
2. Set an expiration of 1–30 days (default 7). Add a password if needed.
   Nextcloud can restrict public sharing or require a password.
3. Choose **Create link**, then **Copy link** and paste it into your draft.

Anyone with the link and any required password can read the shared content.
Manage or revoke the link in Nextcloud. If creation times out, check existing
shares there before retrying to avoid creating a second link.
