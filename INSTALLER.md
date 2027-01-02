# Install or repair SaveGuard

[Back to the quick start](README.md) · [Download the latest release](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest)

For app updates open **Settings → Updates**. After a manual image replacement or rollback, run a forced ShadowMount+ scan and check that `PPSA99187` is registered and its source is available before launching. Starting against stale registration can cause `CE-105773-3` (`0x80940033`). The installer requests a scan after writing the image. Let registration finish before opening SaveGuard.

The installer checks two files. The **app image** contains the interface you see. The **agent** watches for games to close and creates backups. Run `saveguard_installer.elf` with Payload Manager. The installer only installs/repairs the files and starts the **agent**; it **never opens the app** – open **PS5 SaveGuard** from the home screen.

| Installer | Download size | Where the files come from |
| --- | ---: | --- |
| `saveguard_installer.elf` | 15,091,320 bytes | Embedded app and agent, no internet required |

The tested console used firmware 14.42, kstuff, an ELF loader at `127.0.0.1:9021` and ShadowMount+ at `127.0.0.1:10101`. The loader starts the agent. ShadowMount+ makes the app image available to the system.

The same installer targets **13.60, 14.00, 14.10, 14.20, 14.22, 14.23 and 14.40**:
**should work but untested**. Use compatible versions of all prerequisites.
Only **14.42** has been tested on hardware. Check Settings → About SaveGuard
and verify a non-destructive backup before attempting restore or Re-Region.

## Recommended autoload order

In Payload Manager, arrange the autoload entries in this order, from top to bottom.

1. **ShadowMount Plus (ShadowMount+)**
2. **SaveGuard**
3. **NanoDNS**
4. **Kstuff**

For the SaveGuard entry, choose `saveguard_installer.elf`.

## What to expect

1. **Check the installation.** A lock on loopback port `34198` prevents two installers from running together. The installer checks the files locally.
2. **Install or repair if needed.** Valid files skip installation. When a file is missing, incomplete or damaged, the installer verifies the embedded replacement data before putting it in place. As soon as installation or repair starts, a system notification is shown: `PS5 SaveGuard is being installed. Please wait while ShadowMount+ makes the app available. This can take up to a minute.` A newer installer upgrades an older installation (for example 0.6.0, 0.7.0, 0.8.0 or the local 0.8.1 preview) to its embedded 0.10.1 files. Before replacing an existing image it must confirm that ShadowMount+ released it; otherwise the installation is left unchanged. The final 0.10.1 installer was live-tested on the PS5 via autoload: it confirmed ShadowMount+ release, installed the final image and restarted the agent (see `V0.10.1_TEST.md`).
3. **Start the agent.** The installer reads `/health` version and pid. If an agent is running with a different version and supports the loopback-only `/agent/restart` endpoint, the installer stops it cleanly, sends the installed agent to the ELF loader and verifies the new running version. If an older agent lacks that endpoint, the log says explicitly that a manual restart is required instead of claiming the running process was replaced.
4. **Register a newly written image (fresh install or repair only).** ShadowMount+ is asked to `scan` once so the title appears in the library. The installer also writes `/data/PS5SaveGuard/update/offer_update.flag` for the first app start.
5. **Exit – the app is not started.** The installer never launches the app, neither manually nor from the autoload list: open **PS5 SaveGuard** from the home screen. On the **first start after an installation** the app checks the update source immediately; if a newer version is available it opens the offer dialog “Update to vX.Y.Z installieren?” (Cancel / Install now) right away and removes the flag file. If the check fails because the console is offline, the flag stays for the next start; without a newer version the flag is simply removed. Later starts do not show the dialog automatically.
6. **Autoload (optional).** Add the installer to your payload manager’s autoload list to run the check on every console start; with a valid installation it skips installation, starts only the agent and exits. Otherwise run it manually after a restart.

If something fails, check `/data/PS5SaveGuard/installer.log`. The log rotates to `installer.log.old` above 128 KB. Check the two services before retrying. The installer never opens the app; if the title does not appear on the home screen, check that ShadowMount+ is running and run the installer again (it requests a scan after installing the image).

## Where the files go

| Path | Purpose |
| --- | --- |
| `/data/homebrew/PS5-SaveGuard.exfat` | App image |
| `/data/PS5SaveGuard/agent/saveguard_agent.elf` | Background service |
| `/data/PS5SaveGuard/agent/saveguard_agent.sha256` | Expected agent checksum |
| `/data/PS5SaveGuard/install.json` | Image version, size and SHA-256, with optional agent fields |
| `/data/PS5SaveGuard/installer.log` | Setup diagnostics |
| `/data/PS5SaveGuard/update/offer_update.flag` | One-shot marker after a fresh/repair installation: the first app start offers an available update directly; removed when the check completes |

The installer cleans up its own temporary files (`*.download`, `*.part`, `install.json.tmp`). It preserves `config.json`, `backups/`, `agent_token.txt`, `logs/` and the app’s `update/` state.

## Validation and repair

- **App** — The installer checks the regular file, exFAT boot sector (`EXFAT   ` and `0x55AA`), sector and cluster sizes, volume length, FAT, heap and root cluster. The file size must match the declared volume length in bytes. The root must contain `eboot.bin` and `sce_sys`.
- **Agent** — The installer checks the ELF signature and SHA-256 against the saved or embedded hash.
- **Updates** — The app updater records the new image size and hash in `update/applied.txt`. After a successful launch the new app writes `install.json`. This lets the installer recognize an updated image. A structurally valid legacy image without a manifest can be adopted on first use. A hash mismatch against both the existing manifest and embedded hash triggers repair.
- **Embedded assets** - The installer embeds the 67,108,864-byte image and 5,141,440-byte agent, compressed with zlib to about 12 MB and 2.9 MB (15,091,320-byte installer). It verifies both after decompression. Log entries identify `installing PS5-SaveGuard.exfat (embedded)` and `installing saveguard_agent.elf (embedded)`. The installer contains no network code. The app offers an available update on its first start after the installation (see step 5); later app updates use the internet.

## Build from source

See [build prerequisites](BUILD.md) before running these commands. The GUI patch scripts require the corresponding base image and external build inputs.

```powershell
python payload\build.py
python tools\build_helpers.py
python gui-fixes-v0.7.0\build_gui_fix7.py
python installer\build_installer.py
```

The installer build generates `.incbin` blobs compressed with zlib and links without curl or OpenSSL (no network code). `tests/test_release.py` checks the embedded hashes and scans the installer for network dependencies.

[Release history](CHANGELOG.md) · [Known limitations](KNOWN_ISSUES.md) · [GUI tests](docs/gui-functional-test.md)
