# PS5 SaveGuard

> [!IMPORTANT]
> **Highlights in 0.10.6**
> - **Complete in-app updates:** Update installs the matching GUI and background agent together. The updater shows an update toast and never reopens the app in a loop. If the running agent supports controlled restart, it waits 20 seconds before reopening; an old 0.9.1 agent cannot be restarted in place, so SaveGuard shows a clear console-restart hint and does not relaunch.
> - **Console profile names:** SaveGuard shows the PS5 profile names set on the console (for example Daniel, Vivien or Michael) instead of `user_1b651ec6` style IDs, across profile pickers, backup cards, details, confirmations and reports.
> - **Stability and data safety:** failed rollbacks retain their recovery copies, restore previews are read-only and avoid duplicate save folders, retention protects complete backups when mirrors are missing, automatic backups retry after failures or busy periods, and notifications can be controlled in Settings.
> - **Automatic save backups** - SaveGuard runs on the console, detects changed saves and backs them up automatically to your **M.2 SSD** or **USB drive** when you close a game or switch games. You can also back up, restore and protect saves manually from the GUI.
> - **Native Re-Region (Beta)** - the **Re-Region** tab finds installed PS5 games that have saves under a different Title ID and can port supported saves natively on the console, with progress display, safety snapshots, rollback and explicit in-game confirmation.
> - **Also new:** save deletion with safety snapshots, an offline game database with regional variants and covers, search and filters, safer restore/delete previews, a redesigned Settings screen and improved controller navigation.
> - **Community compatibility sync:** explicit Re-Region results can be synchronized between consoles when online. Pending reports stay local during outages and are uploaded on a later start.
> - **Multiple backup targets:** pick one or more destinations with checkboxes; partial failures are shown honestly and fallback copies are never duplicated.
> - **Better settings and storage details:** database, updates and about are at the top; every available target shows real total/free/used/percentage values.
> - **Game database updates in-app:** download, validate and atomically replace the offline database without restarting; the previous database is kept on failure.
> - **Controller and GUI fixes:** compact search with **Suchen** / **Suche beenden** and Circle-close, deterministic focus in Games/Re-Region, **L2/R2**-only category switching, Overview row/column navigation, visible information-only storage cards, and automatic backup loading with a clear localized wait message.
> - **Silent batch backups:** batch backups from **Alle sichern** no longer show repeated system toasts; single, automatic and restore-safety backups still show their toasts.
> - **Re-Region safety gate:** Re-Region requires a complete verified backup of all saves first, offers **Alle sichern** directly, and unlocks automatically after the backup.
> - **Clearer Re-Region states:** green **Unterstützt**, yellow **Ungetestet** (still technically available with a warning), red **Nicht unterstützt**, and a separate database-unavailable state.

## Automatic save backups to M.2 or USB

**Keep your game progress through a factory reset.** SaveGuard automatically copies changed saves to your **M.2 expansion SSD** (default) or a **USB drive**. I tested this myself by resetting my PS5 to factory settings. All the data on my M.2 SSD stayed intact.

1. **Choose one or more drives.** In **Settings**, tick M.2, USB, internal storage or the local repository. All ticked targets receive the backup. **If you choose USB, the USB stick must stay plugged in permanently** – SaveGuard can only back up to a drive that is connected. The M.2 SSD stays installed inside the console. Local storage is exclusive; a config with one destination is migrated automatically.
2. **Play for at least 10 minutes.** By default, SaveGuard backs up changed saves when you **close the game or switch to another game**. The 10 minutes are a minimum session length, not a repeating timer.
3. **Adjust the minimum.** Open **Settings → Minimum playtime**. Set it to **0 minutes** to include short sessions, or choose a longer minimum. You can also back up manually at any time.

> [!IMPORTANT]
> **USB backup:** If you select USB as the backup destination, the USB stick must stay plugged in permanently. SaveGuard only writes backups to the currently connected drive; without the stick, automatic backups fail (`E001`) unless fallback is enabled.
>
> **Before a reset**, make a final manual backup of any recent progress. Check that the selected drive contains the matching `.zip` and `.json` files under `PS5SaveGuard/`. A copy kept only on the console’s built-in storage is lost during a reset. Do not format the backup drive.
>
> **After a reset**, reinstall SaveGuard and start it with your backup drive available. The agent scans the drive and imports backups automatically. Open **Backups**, check the profile and date, then [restore a save](#restore-a-save) or choose **Restore all** for the latest verified copy per game and profile.

[Download the latest release](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest) · [First backup](#make-your-first-backup) · [Restore a save](#restore-a-save) · [Native Re-Region](#native-re-region-beta) · [Troubleshooting](#troubleshooting) · [Release history](CHANGELOG.md)

> [!IMPORTANT]
> SaveGuard is homebrew for an already configured PS5. It requires kstuff, ShadowMount+ and an ELF loader. The project was tested on firmware **14.42**. Compatibility with other versions is unconfirmed.

## Choose a download

Open **Assets** on the [release page](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest). For a first installation, download [saveguard_installer.elf](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest/download/saveguard_installer.elf). It contains the app and agent for that release and installs or repairs both without an internet connection.

An **ELF** is a program your loader can run. The **agent** works in the background. The **app** is the screen you use to view backups and change settings. Both run on the console. No cloud account or always-on PC is needed. The internet is only used when the app checks for or downloads an update.

## Recommended autoload order

In Payload Manager, arrange the autoload entries in this order, from top to bottom.

1. **ShadowMount Plus (ShadowMount+)**
2. **SaveGuard**
3. **NanoDNS**
4. **Kstuff**

For the SaveGuard entry, choose `saveguard_installer.elf`.

## Start SaveGuard

1. Check that your ELF loader and ShadowMount+ are running. The tested ports are `9021` and `10101` respectively.
2. Run `saveguard_installer.elf` using Payload Manager. It checks the app and agent, installs or repairs them if needed, shows a short system notification while ShadowMount+ makes the app available, and starts the **agent** (it never opens the app itself).
3. Open **PS5 SaveGuard** from the home screen. On the first start after an installation the app checks for updates immediately and, if a newer version exists, offers to install it (dialog with **Cancel** / **Install now**). Check the storage destination in **Settings**. The default is the M.2 expansion drive. Choose an available destination before making a backup.
4. The app follows the console language. It includes ten interface languages; open **Settings → Language** to choose one.

Run `saveguard_installer.elf` again after a restart or add it to your payload manager’s autoload list. A valid installation skips the installation step and only ensures the agent is running; the app is always opened from the home screen. For setup details, see the [installer guide](INSTALLER.md).

## Make your first backup

1. Choose a game with an existing save. Close the game completely.
2. Open **Games**, select the game and start a manual backup.
3. Open **Backups**. Match the game, profile and time to the copy you just made.
4. Check for **Verified**. This means the copy passed integrity checks. Keep a second copy on another drive for saves you cannot replace.

SaveGuard keeps five recent versions by default, plus eligible weekly and monthly copies. Protect a particular backup if you want to keep it during automatic cleanup. [All settings](CONFIG.md)

## Restore a save

> [!WARNING]
> Restoring replaces the current save. Check the profile and timestamp first. Start with one game and keep a separate copy of your current progress.

1. Close the game and open **Backups**.
2. Select a verified copy for the same profile. Choose **Restore** and confirm.
3. Wait for completion before starting the game or disconnecting storage. If a current save exists, SaveGuard first creates a safety copy marked `pre_restore`.
4. Launch the game and check your progress.

## Native Re-Region (Beta)

> [!WARNING]
> Native Re-Region changes save identifiers and may replace existing saves. Use it only with saves you can replace. Compatibility differs by game, edition and region, and a successful copy does not guarantee that a game will accept the save.

Open the **Re-Region** tab to see installed PS5 games with saves under a different Title ID. A supported pair can be ported directly on the console:

- SaveGuard shows the source and target details and asks for confirmation before changing anything.
- A safety snapshot is created before writing, and a last port can be rolled back from the Re-Region tab.
- Progress is shown by stage, percentage and save slot during the transfer.
- A port finishes as **technically installed, not confirmed**. Open the game and confirm compatibility manually only after checking that it works.
- After a port, SaveGuard keeps the feedback question open across app restarts. On the next start it asks whether the port worked in game. **Confirmed in game** and **Did not work** are written as explicit user reports to the local compatibility database; **Not tested in game** closes the question without writing a compatibility claim.
- **Unterstützt** (green) means a user confirmed the pair in game; **Ungetestet** (yellow) means there is no test result yet and the transfer is still technically available with a warning; **Nicht unterstützt** (red) is shown only for an explicit incompatible/unsupported result. A missing game database is shown separately as **Datenbank nicht verfügbar**, never as unsupported. PS4 native Re-Region is not supported.

### Tested in game (Beta)

The following games were successfully ported with native Re-Region on PS5 firmware 14.42 and confirmed in game by the user:

| Game | Port | Result |
| --- | --- | --- |
| **Stray** | EU `PPSA02101` → US `PPSA02100` | Save loaded in the US game (2 primary slots). |
| **Need for Speed Unbound** | EU `PPSA01717` → US `PPSA01716` | EU progress loaded in the US game (5 primary slots; existing US save replaced with snapshot). |
| **Grand Theft Auto VI** | `PPSA01547` → `PPSA38500` | Ported progress loaded in the target game (4 primary slots; both releases labelled EU, different Title IDs). |

**DIRT5** (EU `PPSA01551` → US `PPSA01552`) is **untested** again: the former local blanket block is removed once by the 0.10 compatibility migration, so the pair appears as yellow **Ungetestet** and remains technically available with a warning. There is no confirmed success claim for it. **Sackboy: A Big Adventure** (EU `PPSA01288` → US `PPSA01289`) passed the native transfer and rollback test but was not confirmed in game, so it is not counted as a confirmed pair.

Compatibility is specific to the tested title IDs, game versions and setup. See [tested games](docs/reregion-tested-games.md), [native re-region feasibility](docs/native-reregion-feasibility.md), [Re-Region research](docs/re-region-research.md) and [game database](docs/gamedb.md) for details and limitations.

## Game database and user reports

SaveGuard ships with an offline game database: `gamedb/saveguard_gamedb.sqlite` contains 19,373 canonical games and 72,327 regional releases with regional matching, metadata and cover fallbacks. It is read-only and works without internet. The Settings database panel can check `gamedb_manifest.json`, download a newer database, verify it and replace the read-only file atomically while keeping the previous file as `games.db.bak`; user reports in `compat.sqlite` are never overwritten. A missing database is downloaded automatically when online. The panel shows the active database version, creation date and counts, and errors preserve the old database. Sources, schema and generation are documented in [docs/gamedb.md](docs/gamedb.md).

Compatibility reports are kept separately in the console's local `compat.sqlite`, so database updates never overwrite them. The compatibility database grows with explicit user reports from in-game tests. SaveGuard never adds a compatibility claim automatically: a pair stays unknown until a user reports success or failure after testing. Choosing "Not tested in game" resolves the prompt without changing the database. When SaveGuard has internet access, explicit confirmed/incompatible reports are synchronized through the compatibility service and results from other consoles are merged into the local `compat.sqlite`. Only minimal report fields (Title IDs, platform, status, tested date/version/edition/DLC) leave the console; notes, limitations and backup IDs are never uploaded. Local pending reports are kept during outages and uploaded later; remote results never overwrite an unsynced local report. “Not tested in game” is never uploaded. See [sync/README.md](sync/README.md) for the protocol and Worker deployment.

## Delete saves safely

The **Games** menu can delete saves for a selected profile or all profiles, with an explicit confirmation step. SaveGuard refuses to delete saves while the game is running and keeps a snapshot before deletion. The snapshot location is shown in the result. A backend rollback operation is available for recovery; see [save deletion](docs/save-delete-feature.md).

## Troubleshooting

| What you see | What to check |
| --- | --- |
| The app never opens | Check the loader and ShadowMount+. Read `/data/PS5SaveGuard/installer.log` for the failed step. |
| No automatic backup | Check the agent, minimum playtime, exclusions and whether your save changed. To exclude SaveGuard itself, add `PPSA99187` to `excluded_games`. |
| Storage unavailable (`E001`) | Check the selected drive. If USB is selected, make sure the USB stick is plugged in – it must stay connected permanently when used as the backup destination. Automatic fallback is off by default. |
| Game running (`E004`) | Close the game completely before trying again. |
| Verification failed (`E005`) | Keep your current save and try a different verified copy. |
| Profile mismatch (`E007`) | Choose a backup created under the same user profile. |

[Error codes](ERROR_CODES.md) · [Known issues](KNOWN_ISSUES.md) · [Console test results](LIVE_TEST_REPORT.md)

## Updates

Download [the latest installer](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest/download/saveguard_installer.elf) to set up or repair both the app and the background agent. In the app, open **Settings → Updates** to check for a newer release. Choose **Update now** when an update is available. On the first start after installation, an available update is offered automatically. The app downloads the release installer (`saveguard_installer.elf`), shows a short update toast, closes, updates the app image and background agent together, restarts the agent and opens the app again. If an older updater left the app newer than the agent, the new app completes the update automatically. Internet is only needed for update checks and downloads.

## Explore the project

| Goal | Start here |
| --- | --- |
| Understand where files go | [Backup format](BACKUP_FORMAT.md) · [Example configuration](config.example.json) |
| Understand the components | [Architecture](ARCHITECTURE.md) · [Console agent](payload/README.md) |
| Build or test locally | [Build instructions](BUILD.md) · [Tests](tests/) · [Developer handover](HANDOVER.md) |
| Connect a client | [JSON-RPC reference](API.md) · [GUI integration](GUI_INTEGRATION.md) |
| Game database, regional matching and sync | [Game database](docs/gamedb.md) · [Compatibility sync](sync/README.md) · [Re-region research](docs/re-region-research.md) · [Native re-region feasibility](docs/native-reregion-feasibility.md) |
| 0.10.6 release and tests | [Changelog](CHANGELOG.md) · [0.10.6 tests](V0.10.6_TEST.md) · [0.10.2 tests](V0.10.2_TEST.md) · [0.10.1 tests](V0.10.1_TEST.md) · [0.10.0 GUI audit](docs/gui-audit-report.md) · [Functional tests](docs/gui-functional-test.md) · [Destructive tests](docs/gui-destructive-test.md) · [Follow-up checks](docs/gui-zwischenstand.md) |

### Try the interface without a console

From the repository root, start the Python mock service. It uses sample games and saves.

```sh
python -m saveguard mock
```

In another terminal, ask the mock service for its status.

```sh
python -m saveguard call get_status
```

The mock listens on `127.0.0.1:8731`. The console agent uses port `8799` and requires a token for LAN access. Keep the service on a trusted network.

[MIT license](LICENSE)
