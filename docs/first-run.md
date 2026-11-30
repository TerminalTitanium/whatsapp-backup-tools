[← Project overview](../README.md) · [All archiver commands](archiver/command-reference.md) · [Viewer guide](viewer/index.md)

# Your first WhatsApp archive on a Mac

This guide starts with a fresh Mac and one Android phone. The phone can have one or more WhatsApp accounts. When you're done, you'll be able to open and search your conversations on the Mac, with the phone disconnected.

Allow time and disk space for the first copy of your media. Keep the archive on private local storage: readable messages, attachments and backup keys will be stored there. The Viewer runs on your computer, not on a website hosted elsewhere.

## 1. Set up the tools (once)

**Open Terminal:** press Command–Space, type `Terminal`, then press Return. In every command box below, copy the command as shown, paste it into Terminal and press Return. Run one box at a time. Each command is followed by what you should see before moving on.

### Python

This preview was tested with Python 3.11 and 3.12. If you need Python, choose a Python 3.12 release that provides a macOS installer on the [official Python downloads page](https://www.python.org/downloads/macos/). After running the python.org installer, open its Python folder in Applications and double-click **Install Certificates.command** to finish HTTPS setup. Then open a new Terminal window. [Python's macOS installation instructions](https://docs.python.org/3/using/mac.html#installation-steps)

```sh
python3 --version
```

This checks that Python is installed. The project requires Python 3.11 or later. For the versions tested in this guide, look for `Python 3.11.x` or `Python 3.12.x`.

### Install this fork

```sh
mkdir -p "$HOME/WAB-Tools"
```

This creates a `WAB-Tools` folder inside your own Mac home folder. `$HOME` is automatically replaced with your home folder by Terminal; you do not edit it.

```sh
python3 -m venv "$HOME/WAB-Tools/venv"
```

This prepares a dedicated Python environment for the tools, separate from your other software. Wait for the Terminal prompt to return.

```sh
source "$HOME/WAB-Tools/venv/bin/activate"
```

This activates the environment. Your Terminal prompt should now start with `(venv)`.

```sh
python -m pip install "https://github.com/TerminalTitanium/whatsapp-backup-tools/archive/refs/heads/release/managed-archive-preview.zip"
```

This downloads and installs the fork preview from its GitHub review branch, including the software it needs. Wait until the installation finishes. Installing just `whatsapp-backup-tools` by name would install the upstream distribution rather than this preview.

```sh
wab-archiver --version
wab-viewer --version
```

These check that both tools start. For this preview, both should report `0.80+terminaltitanium.1`.

### Update an earlier preview installation

If you already installed this fork preview, its version number can stay the same while the review branch changes. In the Terminal with your existing `(venv)` activated, run these commands to fetch the current branch and verify that the iPhone command is available.

```sh
python -m pip install --force-reinstall --no-cache-dir "https://github.com/TerminalTitanium/whatsapp-backup-tools/archive/refs/heads/release/managed-archive-preview.zip"
wab-archiver import-ios --help
```

The last command prints usage for adding a local iPhone backup. A fresh installation can skip this update step.

### Install Android USB tools

ADB is Google's Android Debug Bridge, the official tool that lets an authorized computer communicate with a connected Android phone. Try:

```sh
adb version
```

If you see an Android Debug Bridge version, skip the download below. Otherwise:

1. Open [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools). Download **SDK Platform-Tools for Mac** and extract the ZIP file by double-clicking it in Finder, if your browser hasn't extracted it already.
2. In Finder, go to your home folder (Command–Shift–H), open `WAB-Tools`, and move the whole extracted `platform-tools` folder into it. The folder should contain the `adb` program.
3. Back in Terminal, run:

   ```sh
   export PATH="$HOME/WAB-Tools/platform-tools:$PATH"
   adb version
   ```

   This makes the USB tool available in this Terminal window and prints its version. If Terminal still says `command not found`, check the folder placement before continuing.

## 2. Prepare your own Android phone

Open WhatsApp on your phone and check **Settings → Chats → Chat backup** for each account you want to archive. Create a fresh backup. For a typical non-rooted Android phone, use WhatsApp’s own end-to-end encrypted backup with an encryption key you control; the [Android setup guide](archiver/setup-android.md) explains those settings. If you already have a supported encrypted backup, you need its corresponding key. A plaintext backup does not need a key. If you do not possess the correct key, do not select that encrypted backup for import.

**Only if your backup is encrypted:** create a folder for your key files.

```sh
mkdir -p "$HOME/WAB-Tools/keys"
chmod 700 "$HOME/WAB-Tools/keys"
```

This creates a folder inside `WAB-Tools` that only your Mac user can access. If you have a known 64-character encryption key for your backup, open TextEdit, choose **Format → Make Plain Text**, enter only that key, and save it as `backup-key.txt` inside the new `keys` folder (if TextEdit asks which extension to use, choose `.txt`). For two different keys, save separate files with distinct names. Do not put keys directly into Terminal commands. When the Archiver asks for a local key file path, enter the file's path, not the key itself. For the example filename, type `~/WAB-Tools/keys/backup-key.txt` (exactly as shown) and press Return. You will be prompted only if a selected encrypted backup needs its key.

Your WhatsApp phone number identifies the account that owns the chats. Its Android backup encryption key unlocks the selected backup file. Terminal asks for these separately.

On the phone, in Android Settings, find **Developer options** and enable **USB debugging**. If Developer options isn't visible, consult the phone manufacturer's instructions for enabling it. Connect the unlocked phone to the Mac with a USB data cable. When Android asks whether to allow USB debugging, accept the request for your own Mac.

```sh
adb devices
```

This lists connected Android devices. Below `List of devices attached`, you should see one device with status `device`. If it says `unauthorized`, unlock the phone and accept its authorization request. If no device appears, try another data cable or USB port. Disconnect other Android phones before starting.

## 3. Make your first archive

```sh
mkdir -m 700 -p "$HOME/WhatsApp-Archive"
```

This creates your collection folder, `WhatsApp-Archive`, inside your Mac home folder with access restricted to your user. It is separate from the software installation.

```sh
wab-archiver update --root "$HOME/WhatsApp-Archive" --device my-android
```

This copies the phone's available backups and media into the collection, then creates or updates the selected account archives. **Paste it as written.** `my-android` is a name you give to this physical phone, not its phone number or its model. The name can stay exactly `my-android`. Use it on every later update of this same phone; if you eventually archive another Android device, give that device a distinct name.

The first copy may take a while. Keep the phone connected until the command finishes and Terminal returns to the prompt. During the update, read the questions in Terminal:

- **Select full backups by number:** if the program lists several numbered backups, type the number(s) you want, separated by spaces (for example, `1 2` selects the first two entries). If it finds just one, it selects it automatically. Select only backups you intend to archive; do not assume that every full backup is a different account.
- **Local key file path:** enter the path of the matching key file from step 2 if asked.
- **Select increments by number, or enter none:** increments are newer backup pieces associated with that full backup. Select those known to belong with it; type `none` if you intentionally want only the full backup.
- **Enter the owning international phone number:** after reading the local chat preview, type the actual WhatsApp phone number of the owner, starting with `+` and the country code. Do not enter `my-android` here. If you're unsure which account a backup belongs to, press Return at this question to cancel it rather than guessing.
- **Use this backup as the next update…?** When prompted about an existing account, answer `yes` only if it is the next backup for that same account. Otherwise answer `no`.

At the end, check each account's status in the update summary. `complete` indicates a completed update; `complete-with-conflicts` means the archive can be opened but you should review unresolved attachments in its reports. If a capture or account import fails, follow the error shown in Terminal; one account may have finished even if another failed.

## 4. Open your archive

```sh
wab-viewer --collection "$HOME/WhatsApp-Archive/wab"
```

This starts the local Viewer. It should open your browser automatically. If it doesn't, visit `http://127.0.0.1:5000` in your browser. The Viewer opens an available account; use the **Account** selector in the top bar to choose another account. You can now search a chat, read messages, open photos or documents and play saved voice notes.

You can safely disconnect the phone after the update has finished. Leave Terminal running while you browse. When you're done, return to the Terminal and press **Control–C** (not Command–C) to stop Viewer. You can then close Terminal. The archive remains on your disk.

If Terminal reports that port 5000 is already in use, run this command and open `http://127.0.0.1:5001` in your browser.

```sh
wab-viewer --collection "$HOME/WhatsApp-Archive/wab" --port 5001
```

### Where is my data?

```sh
open "$HOME/WhatsApp-Archive"
```

This opens the collection folder in Finder. Inside you will see:

- `sources/my-android/` — the saved device backups, copied media, keys and update reports.
- `wab/` — a folder for each confirmed WhatsApp account, named by its international phone number. These are the readable archives that Viewer opens.

Keep both `sources` and `wab` when backing up or moving your collection. The update summary and attachment reports remain in the dated folders within `sources/my-android/logs/`. The saved sources enable an offline rebuild; deleting them would lose that option.

## 5. Return later to update or read

If you closed Terminal, open it again and run these commands to reactivate your tools:

```sh
source "$HOME/WAB-Tools/venv/bin/activate"
export PATH="$HOME/WAB-Tools/platform-tools:$PATH"
```

You do not need to reinstall the fork. To read your saved archive without the phone, run the Viewer command from step 4 again.

To update it instead, stop any running Viewer with Control–C, connect and authorize the same Android phone, prepare the latest WhatsApp backup, and run:

```sh
wab-archiver update --root "$HOME/WhatsApp-Archive" --device my-android
```

The update reuses confirmed selections when possible. It asks again if it needs a new backup key or account confirmation. Then open Viewer as before.

## When you move to an iPhone

**Beta:** iPhone extraction has not been verified on a physical iPhone for this preview. Synthetic local backups exercise the supported workflow. Keep your existing Android archive and test with a private copy before relying on it.

The example below adds a readable, completed local backup of your iPhone to an account you previously archived from Android. The number must be that account's existing confirmed WhatsApp number. Android history stays available and the iPhone history becomes another source within that same account. The two histories have separate timelines and search results. This does not merge duplicate messages across platforms, restore WhatsApp to your iPhone, or transfer data between phones.

This managed workflow requires a completed, unencrypted **computer backup** of your iPhone. The password for an encrypted Finder backup and an Android WhatsApp backup key serve different purposes. If your computer backup is encrypted, the standalone iPhone archive workflow accepts its known password. Follow [Apple's backup instructions](https://support.apple.com/en-us/118426) and the [iPhone guide](archiver/setup-ios.md) for compatibility and limitations. Do not change the backup's security settings just to run a beta test.

1. Stop Viewer. In Terminal with your tools activated, paste both lines and press Return to start the prompt. Leave Terminal waiting for the path.

   ```sh
   printf 'Paste the copied iPhone backup folder path, then press Return: '
   IFS= read -r WAB_IOS_BACKUP
   ```

2. Switch to Finder. Select the individual completed backup folder containing `Manifest.plist` and `Manifest.db`. Press **Option–Command–C** to copy its full path. Return to the waiting Terminal, press **Command–V** and then Return. Terminal remembers this path for the next commands.
3. Check whether the backup is readable:

   ```sh
   wab-archiver check-ios-backup --ios-backup "$WAB_IOS_BACKUP"
   ```

   This prints aggregate chat and message counts for a compatible unencrypted backup. If the check fails, stop and consult the [iPhone beta guide](archiver/setup-ios.md). A successful check does not guarantee all attachments are present. For WhatsApp Business, use the same command with `--business` added at the end and use that option also for the import below.
4. Add the backup to your account:

   ```sh
   wab-archiver import-ios --root "$HOME/WhatsApp-Archive" --device my-iphone --ios-backup "$WAB_IOS_BACKUP"
   ```

   This asks for the existing account's WhatsApp number and lists known accounts. Enter the actual international number shown in WhatsApp Settings on your iPhone, including `+` and country code. Choose only the account that owns this backup. `my-iphone` is a name you give to this phone; keep it the same for later backups from that phone. An exact repeat reuses the previously imported source.
5. Open the collection again:

   ```sh
   wab-viewer --collection "$HOME/WhatsApp-Archive/wab"
   ```

   Use the **Account** selector to choose your existing account and **Source history** to choose its Android or iPhone history. Check both the older conversations and the new iPhone conversations. If you only want a standalone iPhone archive rather than continuing an Android account, follow the [standalone iOS beta guide](archiver/setup-ios.md).

## Need other options?

- [Archiver command reference](archiver/command-reference.md): offline imports, report details, media recovery and rebuilds.
- [Viewer guide](viewer/index.md): supported chat features, search, media and other ways to open archives.
- [Fork release notes](../RELEASE_NOTES.md): what's new and what has been tested.
