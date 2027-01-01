# PS5 SaveGuard release notes template

Every release text MUST contain the changelog and the three sections below, in this order.

```markdown
## <version> - <date>

<changelog>

## Installation
1. You need a configured PS5 with an ELF loader and ShadowMount+ running.
2. Download `saveguard_installer.elf` from the release assets.
3. Add it in Payload Manager and run it once, or keep it in the autoload list.
4. Open **PS5 SaveGuard** from the home screen. The installer never launches the app itself.

## Autoload order
Keep these entries in this order from top to bottom in Payload Manager:
1. ShadowMount Plus (ShadowMount+)
2. SaveGuard — select `saveguard_installer.elf`
3. NanoDNS
4. Kstuff

## Installer purpose
`saveguard_installer.elf` installs SaveGuard only if it is not already present, or if the installed app/agent needs repair or update. If a valid installation already exists, it skips installation and only ensures the background service (agent) is running and available. It never opens the app; start PS5 SaveGuard from the home screen.
```

Before publishing, check the autoload order and installer behavior against `README.md` and `INSTALLER.md`. Update this template and the release text if the software behavior changes.
