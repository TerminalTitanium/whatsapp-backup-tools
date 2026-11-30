<p align="center"><img src="icon.svg" width="72" height="72" alt=""></p>

# WhatsApp Backup Tools · TerminalTitanium fork

Capture an Android phone once, unplug it, and keep a separate, searchable archive for each WhatsApp account. Open one local Viewer to move between accounts. If two attachment candidates disagree, the archive keeps the conversation and records which attachment it could not verify.

**Fork preview for review · Python 3.11+ · Android USB capture on macOS.** The iPhone workflow is a separate beta for existing local backups. Extraction from a real iPhone has not yet been tried for this fork.

[Install the preview](#install-the-preview) · [Update two accounts](#update-two-accounts) · [Test an iPhone backup](#test-an-iphone-backup) · [Fork release notes](RELEASE_NOTES.md)

## Install the preview

Use the review branch to build the fork in a fresh virtual environment. The commands below use a macOS terminal with Git and Python 3.11 or newer. If you already checked out the draft PR locally, start at the virtual environment step in that checkout.

```sh
git clone --branch release/managed-archive-preview https://github.com/TerminalTitanium/whatsapp-backup-tools.git
cd whatsapp-backup-tools
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
wab-archiver --version
wab-viewer --version
```

Both commands should report **0.80+terminaltitanium.1**. The fork preview is distributed through GitHub. The unqualified package name on PyPI installs the upstream distribution.

<details>
<summary>Build and install the fork wheel</summary>

From this checkout with the virtual environment active, build a wheel for the reviewed source. The build downloads dependencies where needed.

```sh
python -m pip wheel --no-deps --wheel-dir dist .
```

In a fresh virtual environment, point pip at the wheel you built. Replace the directory in this example with its actual location.

```sh
python -m pip install "/path/to/dist/whatsapp_backup_tools-0.80+terminaltitanium.1-py3-none-any.whl"
wab-archiver --version
wab-viewer --version
```

</details>

## Update two accounts

1. Prepare the phone's WhatsApp backup and authorize USB debugging on your Mac. Have the local decryption key file for each encrypted backup available. Use the same device label for later captures of this phone. [Android setup](docs/archiver/setup-android.md)
2. Create a collection directory. Connect the phone and start the update from an interactive terminal.

   ```sh
   mkdir -p "$HOME/WhatsApp-Archive"
   wab-archiver update --root "$HOME/WhatsApp-Archive" --device phone
   ```

3. If prompted, select the full backups for accounts A and B. For each selection, provide its key file when needed, confirm which increments belong with it, and identify the owner by international phone number. A successful decryption establishes that the key fits the database. Use the local preview to check which account owns it. If only one account has a backup on the phone, you can update that account on its own.
4. Open the collection after the update. Choose an archive, browse or search its chats, then use the archive selector to open the other account. The default address is `http://127.0.0.1:5000`.

   ```sh
   wab-viewer --collection "$HOME/WhatsApp-Archive/wab"
   ```

For the next update, stop Viewer, connect the same phone, and repeat the update command. An exact repeat can reuse confirmed attribution and keys. A new full backup can join an existing account's history after confirmation. The update prints a summary and saves it as `sources/phone/logs/<snapshot>/update-summary.json`. Inspect each account's status and its report paths there. You can disconnect the phone and use a saved snapshot for an offline import or rebuild. [Archiver command reference](docs/archiver/command-reference.md)

## How the archive fits together

![Android device snapshots feed separate account archives. Verified Mac attachments and avatars are optional inputs. An existing iPhone backup has a separate standalone beta path. One local Viewer can open distinct archive roots.](docs/images/fork-archive-workflow.svg)

- **Sources** contain dated Android database snapshots, contacts, a cumulative media inventory and saved files. Import selects the full database, key and associated increments for one owner. Replay uses the retained sources and ordered receipts to rebuild that account in an empty destination.
- **Working archives** live under `wab/<international-number>/`. Each keeps its own chat database, search index and attachment paths. A conflict-only result can finish as `complete-with-conflicts`. Viewer can open the archive and a later update can continue. The CSV report preserves the unresolved attachment and its reason. Source failures or unreadable databases can still leave an update incomplete.
- **Optional Mac inputs** have separate uses. A confirmed attachment mapping connects local bytes to a particular message. An avatar package connects a portrait to a particular account and contact or group. Names and avatars can be refreshed while existing attachment paths stay stable. [Recovery and avatar commands](docs/archiver/command-reference.md)
- **Viewer** can open one archive, discover archives under the collection's `wab/` directory, or take explicit roots from different directories. To open two named roots, run `wab-viewer "/path/to/archive-A" --archive "/path/to/archive-B"`. Each archive has its own chats, search results and media. [Viewer guide](docs/viewer/index.md)

## Test an iPhone backup

The standalone iOS path reads a completed local Finder, Apple Devices or iTunes backup. **Real iPhone extraction has not been tried for this fork.** Synthetic backups exercise regular WhatsApp and WhatsApp Business. To help test, use a private copy of your own backup and select the individual directory containing `Manifest.plist` and `Manifest.db`.

```sh
wab-archiver check-ios-backup --ios-backup "/path/to/completed/backup"
```

The read-only check accepts unencrypted device backups and reports aggregate counts. If it succeeds, follow the beta guide to build a **new standalone archive** outside the backup, open it in Viewer, and check a known chat, search result and attachment. Add `--business` for WhatsApp Business and choose a separate destination. The guide covers encrypted backups and how to share a redacted result. [iPhone beta testing guide](docs/archiver/setup-ios.md)

## Screenshot slots

Reserved for screenshots made with example accounts and synthetic conversations. The paths below are planned filenames. See the [screenshot plan](docs/images/fork/README.md).

| Planned screenshot | What it will show | Reserved path |
| --- | --- | --- |
| Switch archives | Two example account archives in one Viewer, with the archive selector visible | `docs/images/fork/archive-switcher.png` |
| Browse a conversation | A synthetic chat with one verified photo and a sample contact avatar | `docs/images/fork/conversation.png` |
| Review an update | A two-account summary showing an unresolved attachment count and per-account status | `docs/images/fork/update-summary.png` |

## Upstream and license

This fork builds on **auanasgheps' WhatsApp Backup Tools**, which provides the Archiver, Viewer, and core Android and iOS backup handling. The project is licensed under **GPL-3.0-or-later**. WhatsApp Backup Tools is independent of WhatsApp. [Upstream repository](https://github.com/auanasgheps/whatsapp-backup-tools) · [License](LICENSE)

Upstream credits include Wa_Immich_Tagger for Android query inspiration, whatsapp-chat-exporter for the iOS reading approach, wa-crypt-tools and iphone-backup-decrypt for decryption, Pico CSS for Viewer styling, and wa-proto and Baileys for protocol references. [Upstream acknowledgments](https://github.com/auanasgheps/whatsapp-backup-tools/tree/0ad5ff994382b28656e47946b8c29506972dfcff#credits-and-thanks)
