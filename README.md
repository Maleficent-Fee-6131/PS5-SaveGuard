<div align="center">

# PS5 SaveGuard

Automatic game save backups to M.2 or USB, directly on your PS5.

[**Download the installer**](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest/download/saveguard_installer.elf) · [What's new](CHANGELOG.md) · [Documentation](docs/README.md)

</div>

## Features

| | What you can do |
|---|---|
| **Back up** | Save changed progress when you close or switch games. Choose one or more drives, or run **Back up all** manually. |
| **Restore** | Pick a verified backup by game, profile and date. SaveGuard makes a safety copy before replacing an existing save. |
| **Re-Region · Beta** | Transfer a PS5 save to another regional edition of the same game and share your in-game result. [Tested games](docs/reregion-tested-games.md) |
| **Manage** | Protect favorite backups, adjust retention and check for updates in the app. |

## Installation

**Firmware:** 14.42 tested on hardware. **13.60, 14.00, 14.10, 14.20, 14.22, 14.23 and 14.40: should work but untested.**

1. Use a configured PS5 with a compatible ELF loader, ShadowMount+ and Kstuff.
2. Download [`saveguard_installer.elf`](https://github.com/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest/download/saveguard_installer.elf) and run it in Payload Manager.
3. Open **PS5 SaveGuard** from the home screen. Choose your backup drive in **Settings**.

The installer installs or repairs SaveGuard when needed and starts the background agent. It never opens the app. After a reboot, run it again or use this **autoload order**:

1. ShadowMount Plus (ShadowMount+)
2. SaveGuard — `saveguard_installer.elf`
3. NanoDNS
4. Kstuff

## Tips

- **First backup:** Close the game, back it up and look for **Verified** under **Backups**. Keep USB connected if you use it.
- **Short sessions:** The default 10 minutes is a minimum playtime. Set it to **0** to include shorter sessions.
- **Before a reset:** Keep a verified copy on a separate drive. A reset erases backups stored only on internal storage.
- **Re-Region:** Back up all saves first. Confirm the exit dialog, start the target game, load your save and reopen SaveGuard to report the result. [How sync works](sync/README.md)

[Setup guide](INSTALLER.md) · [Settings](CONFIG.md) · [Error codes](ERROR_CODES.md) · [Known issues](KNOWN_ISSUES.md) · [License](LICENSE)
