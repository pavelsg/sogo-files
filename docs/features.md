# Using Nextcloud Files in SOGo

## Connect your account

Open **Preferences → Nextcloud → Connect Nextcloud**, then choose
**Open Nextcloud authorization**. Approve access in Nextcloud and return
to SOGo. If you opened Preferences from the attachment picker, return to
the draft and refresh the picker.

Your primary mailbox has one connection, shared across sender identities.
The Files tab shows the internal Nextcloud user ID, which can differ from
your login name. To remove the connection, choose **Disconnect** in
**Preferences → Nextcloud**. Follow any instructions to revoke access in
Nextcloud if SOGo cannot confirm revocation.

## Choose a copy or a link

An **attachment** gives the recipient a copy that they can keep. A **share
link** lets you revoke future access in Nextcloud. Files above the attachment
limit can only be shared by link, subject to your server's sharing policy.

Public links grant read-only access. Choose an expiration of 1–30 days
(default 7) and, if needed, a password. Send the password separately.
Anyone with the link and any required password can access the item.

**Discarding a draft or disconnecting your account leaves the link active.**
Revoke it in Nextcloud if you change your mind.

### Start a message from Files

1. Allow pop-ups for SOGo. In the **Files** tab, choose **Send by email**
   from a file's three-dot menu or select the envelope on its Gallery card.
   This action is available for files only.
2. Select **Attachment** or **Share link**. For a link, review the expiration
   and password settings before choosing **Open draft**.
3. SOGo opens a new message on your primary mail account and leaves Files
   open. Add recipients, review the message and wait for any upload to finish
   before sending.

![Send by email in SOGo Files with Share link selected and expiration and password options visible](images/files.png)

### Add a file to an existing draft

Choose **Attach from Files** in the composer.

- For a copy, double-click a file in either view or choose **Attach** from
  the List menu or Gallery card. Wait for the upload to finish.
- For a link, use **List view** and choose **Share link** from the three-dot
  menu. Review the settings and choose **Create and insert link**. HTML
  messages show the filename as the link text. Plain text includes the
  filename and URL.

To copy a link without composing a message, choose **Share link** in the
Files tab and create the link there.

## Save a received attachment

Choose **Save to Nextcloud** beside the attachment's Download button. Browse
to the destination or create a **New folder**, then choose **Save here**.
The same size and naming rules apply as for [uploads](#upload-files).

## Browse and search

In Files or **Attach from Files**, select the magnifying glass beside the
folder path and type part of a filename. Search covers all accessible files
by default. Inside a folder, choose **This folder** to search that folder
and its subfolders. Each match includes its parent path.

Use **Previous page** and **Next page** to browse 50 results at a time.
Changing the query or scope returns to page one. Press **Escape** or select
the back arrow beside the search field to return to the previous view.

**Gallery view** shows thumbnails when available and icons otherwise.
**List view** restores the table in the same folder. Use the three-dot
menu for actions such as downloading a file.

The Files sidebar includes **All files**, **Personal files**, **Favorites**
and an expandable **Folder tree**. Other views depend on your account.

- **Recent** shows up to 100 files and empty folders from the last 14 days.
  It uses upload and modification activity where available and falls back
  to modification dates.
- **Shares** lists incoming, outgoing and public-link shares.
- **Team folders** lists visible group mounts when the Nextcloud Team
  folders app is enabled.
- **Tags** lists visible system tags.

## Open in Nextcloud

Choose **Open in Nextcloud** from a file or folder's three-dot menu or
select the arrow on its Gallery card. The new tab uses your browser's
Nextcloud session. If prompted, sign in with an account that can access
the item. This action leaves your folder or draft open and creates no
public share.

## Upload files

Open a destination in the Files tab in either view. To create one, choose
**New folder**, enter its name and open it. Choose **Upload files** and
select one or more files. SOGo skips and reports duplicate names, preserving
existing files. The configured upload limit, Nextcloud folder permissions,
file policies and storage quotas apply.
