# Native Re-Region (Beta) — tested games

State: 01.01.2027, PS5 firmware 14.42, local 0.11.0 test build.

The following games were successfully ported on the console with SaveGuard's native Re-Region flow and confirmed by the user in game. These are the only pairs currently documented as successful in-game tests.

| Game | Source save | Target game | Save slots | Result |
| --- | --- | --- | ---: | --- |
| **Ghost of Tsushima** | US `PPSA02225` | Asia `PPSA03210` | 12 primary slots | **Confirmed in game:** Continue loaded into gameplay. No target save overwritten. Explicit GUI feedback synced to production at revision 2. |
| **Stray** | EU `PPSA02101` | US `PPSA02100` | 2 primary slots | **Confirmed in game:** the ported save loaded and the user closed the game normally. |
| **Need for Speed Unbound** | EU `PPSA01717` | US `PPSA01716` | 5 primary slots | **Confirmed in game:** the EU progress loaded in the US game. Existing US save was replaced with explicit overwrite and a snapshot; 2 `sdimg_sce_bu_*` mirrors were skipped. |
| **Grand Theft Auto VI** | `PPSA01547` | `PPSA38500` | 4 primary slots | **Confirmed in game:** the ported progress loaded in the target game. The database labels both releases EU; they have different Title IDs. Existing target save was replaced with explicit overwrite and a snapshot. |

## Untested / former blanket block removed

- **DIRT5** — EU `PPSA01551` → US `PPSA01552`: shown as **Ungetestet** (yellow) and still technically available with a warning. The former local `incompatible` row is removed once by the 0.11 migration (`dirt5_legacy_incompatible_reset_0_11`); there is no blanket block and no confirmed success claim. The earlier observation that a ported save did not start on one test console remains historical context only. An explicit future user report is still stored normally.

## Technical transfer without in-game confirmation

- **Sackboy: A Big Adventure** — EU `PPSA01288` → US `PPSA01289`: native copy, snapshot and rollback were tested successfully, but only a launch smoke test was done. It is **not** counted as an in-game-confirmed pair.

## Reporting the in-game result

After a successful port, SaveGuard saves the pending question in `saveguard-last-port.json`. Confirm the exit dialog, start the target game manually and load the save. On the next SaveGuard start, an increased launch count for that Title ID enables "Confirmed in game" and "Did not work". Both write explicit user reports to `compat.sqlite`. "Not tested in game" closes the question without adding a compatibility entry. The neutral option is focused by default, and a failed database write leaves the question pending.

Closing a question with Circle leaves it for a later start and advances to the next unanswered port. Older questions survive another port. Each answer applies to the displayed transfer only. Rollback remains limited to the last transfer with its original snapshot. A missing snapshot does not prevent answering.

If SaveGuard reports a local write failure, choose **Retry** before closing the app. This retries only local storage. A compatibility report may already have reached the agent. Closing the app before the retry succeeds can leave the question pending or lose newly created local data.

Confirmed and failed reports are also synchronized with the community compatibility service when the app is online. Only the two Title IDs, platform, status and tested date/version/edition/DLC are uploaded; local notes, limitations and backup IDs are not. Results from other consoles are merged into the local `compat.sqlite`. An offline report remains pending locally and is uploaded on a later start. “Not tested in game” is never uploaded. See [sync/README.md](../sync/README.md).

## Important notes

- Confirmation is never set automatically by a port. SaveGuard installs a port as technically installed and unconfirmed; a user must explicitly confirm that the save works in game.
- Results apply to the tested title IDs, game versions and setup on firmware 14.42. Compatibility can differ by game version, edition, DLC and region.
- A safety snapshot is created before writing, and the last port can be rolled back from the Re-Region tab. Keep backups of saves you cannot replace.
- Full test details: [Native Re-Region feasibility](native-reregion-feasibility.md).
