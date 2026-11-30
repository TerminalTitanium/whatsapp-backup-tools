<p align="center"><img src="icon.svg" width="72" height="72" alt=""></p>

# WhatsApp Backup Tools · TerminalTitanium fork

**Keep your WhatsApp history on your computer — even after you change phones.**

Make a local archive of your own chats, photos, videos, documents and voice messages. Read and search it in your browser without your phone connected or a WhatsApp login. Keep the archive and its source backups under your control.

[Start here: first archive on a Mac](docs/first-run.md) · [Moving to iPhone](docs/first-run.md#when-you-move-to-an-iphone) · [Viewer guide](docs/viewer/index.md) · [All commands](docs/archiver/command-reference.md) · [What's new in the fork](RELEASE_NOTES.md)

> **Preview for review.** The main workflow is an Android phone connected to a Mac by USB. iPhone backup reading is in beta: tested with synthetic backup files, not yet verified on a physical iPhone. Install the fork from GitHub rather than the upstream PyPI package.

## Why use this fork?

### One phone, two WhatsApp accounts

![One Android phone contains two WhatsApp accounts. One USB capture feeds separate Account 1 and Account 2 archives.](docs/images/fork/one-phone-two-accounts.svg)

Whether you keep personal and work accounts or just one account, capture the phone once. Choose which backups belong to each account. Each account gets its own archive, media and search results; one Viewer lets you switch between them.

### Change phones, keep your account archive

![Account 1 gains an iPhone history alongside its Android history. Account 2 keeps its own Android history.](docs/images/fork/account-continuity.svg)

When the same WhatsApp number moves to an iPhone, you can add a readable local iPhone backup to that existing account archive. Both histories remain available under the same account. Each source has its own timeline and search, not a merged, cross-platform conversation database. An exact repeat of an iPhone import reuses that backup. The tool does not migrate WhatsApp itself to another phone. [Try this beta workflow](docs/first-run.md#when-you-move-to-an-iphone).

### Back up once, update later

![Choose a full Android backup and its updates, inspect the local preview, confirm the owner’s international number and retain the inputs for offline replay.](docs/images/fork/capture-and-replay.svg)

The fork separates copies of the original phone backups from the archives you open every day. Subsequent Android updates reuse previously captured files. If you need to rebuild an archive, its saved sources and import records let you do that offline, without reconnecting the phone.

### Keep your history useful

- Browse conversations, search messages, look through a media gallery, play voice notes and view call history in the local Viewer.
- Keep previously archived messages and verified media when later Android backups omit them. Conflicting attachment candidates are reported, not silently substituted.
- Optionally restore missing attachments from verified local Mac files and refresh contact names or avatars without moving already archived attachments.

![Illustrated Viewer with Account 1 selected, Account 2 available, and a sample conversation open in Account 1’s iPhone history.](docs/images/fork/local-viewer.svg)

![A verified file returns to its original message. A local avatar is matched to the account and exact contact or group. Other contacts use initials.](docs/images/fork/optional-media.svg)

## Make your first archive

**New to the command line?** Follow the [step-by-step Mac guide](docs/first-run.md). It explains how to install Python and the Android USB tools, set up the fork, prepare your own WhatsApp backup, start the update and open your archive. All main commands can be pasted as written.

Already installed the fork and prepared your phone? These are the two commands you will return to, after activating the tools as described in the guide.

Connect and authorize your Android phone. Create the archive folder and copy the phone's available backups:

```sh
mkdir -m 700 -p "$HOME/WhatsApp-Archive"
wab-archiver update --root "$HOME/WhatsApp-Archive" --device my-android
```

`my-android` is simply your name for this physical phone. You can paste these commands unchanged. Wait until the update finishes, following any account selection questions in Terminal.

Open the saved conversations in your browser:

```sh
wab-viewer --collection "$HOME/WhatsApp-Archive/wab"
```

Use the Account selector to choose the archive you want to read. For an account with both Android and iPhone history, use Source history to choose which one to browse. Press Control–C in Terminal to stop Viewer before the next update.

Your copy of the phone's data and the readable archive both live in `WhatsApp-Archive` in your Mac home folder. Keep both folders for future updates and recovery. You can use a different storage location later; the first-time guide intentionally uses one consistent location.

## More ways to use it

| I want to… | Guide |
| --- | --- |
| Understand or customize the Android update | [Android setup](docs/archiver/setup-android.md) · [Archiver commands](docs/archiver/command-reference.md) |
| Rebuild an archive or recover missing attachments | [Reports, recovery and replay](docs/archiver/command-reference.md) |
| Test a standalone iPhone or iPad archive | [iOS beta guide](docs/archiver/setup-ios.md) |
| Open an existing archive, search or use multiple archives | [Viewer guide](docs/viewer/index.md) |
| Review the preview's changes and testing limits | [Fork release notes](RELEASE_NOTES.md) |

## Upstream and license

This fork builds on [auanasgheps' WhatsApp Backup Tools](https://github.com/auanasgheps/whatsapp-backup-tools), which provides the Archiver, Viewer, and core Android and iOS backup handling. It adds the managed capture, per-account archive, offline rebuild, and account continuity workflows described above. The project is licensed under [GPL-3.0-or-later](LICENSE) and is independent of WhatsApp.

Upstream credits include Wa_Immich_Tagger for Android query inspiration, whatsapp-chat-exporter for the iOS reading approach, wa-crypt-tools and iphone-backup-decrypt for decryption, Pico CSS for Viewer styling, and wa-proto and Baileys for protocol references. [Upstream acknowledgments](https://github.com/auanasgheps/whatsapp-backup-tools/tree/0ad5ff994382b28656e47946b8c29506972dfcff#credits-and-thanks)
