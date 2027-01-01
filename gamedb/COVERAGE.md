# SaveGuard game database coverage

Generated: 2026-12-31T00:00:00Z  
Database version: 2026.12.31.1 (schema 1)  
Database: `saveguard_gamedb.sqlite` - 35,532,800 bytes, SHA-256 `70dd5cc7674b144de49b674cd048f96312829108b6abd87911a56178424a07df`

## Source

- **andshrew/PlayStation-Titles** (MIT) - <https://github.com/andshrew/PlayStation-Titles>
- Source snapshot `All_Titles.json`: 72,327 entries, SHA-256 `8c6a7cd96f9dd2df49819b2cf9af0e62dd3af057f22415f307fd00641d5f2955`
- No data from online save services or personal data was used.

## Counts

- Canonical games: 19,373
- Release records (regional title entries): 72,327
- Titles / aliases: 91,700 / 97
- Editions derived from title names: 11
- Seed covers embedded: 55 + generated placeholder

### By platform (releases)

- OTHER: 17
- PS4: 48,710
- PS5: 23,600

### By region (releases)

- AS: 7,030
- EU: 21,851
- INT: 11
- JP: 10,301
- KR: 45
- UNK: 9,821
- US: 23,268

## Notes

- A canonical game is grouped by PSN `conceptId`; entries without `conceptId` remain separate games and are never merged by name alone.
- `dlc_or_addon` / `app_or_media` are heuristic flags derived from title names/IDs; they are hints, not authoritative metadata.
- Edition labels are derived from title-name keywords (Standard/Deluxe/Ultimate/...); an empty edition means unspecified.
- Region groups are derived from the first letter of the PSN region/publisher prefix (U=Americas, E=Europe, J=Japan, H=Asia, K=Korea, I=International).
- Cover art embedded in the database are the existing SaveGuard seed icons; cover art remains the property of its publishers.
