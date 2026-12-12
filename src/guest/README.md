# Guest files

These files run inside the sandbox VM. Setup copies them into the VM disk; nothing here runs on the host.

| File | Purpose |
| --- | --- |
| `gapbox-guest.ps1` | Main guest script: display, sound, controller, capture helpers, game start, host commands |
| `launch-gapbox.vbs` | Starts the guest script with no window (first logon, Run key, game shortcut) |
| `unattend.template.xml` | Unattended Windows setup; `{{PASSWORD}}` is filled in by setup |
| `deps-install.ps1` | Installs the game's staged dependencies before it starts |

## Layout inside the VM

```
C:\Gapbox\
  gapbox-guest.ps1  launch-gapbox.vbs  deps-install.ps1
  tools\     gapbox_capture.exe  gapbox_audio.exe  gbshm.sys
             gb_game.txt   exe name of the running game, written by the guest script
  drivers\vdd\     virtual display driver (.inf/.cat/.dll)
  drivers\vad\     virtual audio driver (.inf/.cat/.sys)
  drivers\vigembus\  ViGEmBus installer (.exe)
  display.txt   optional, WIDTHxHEIGHT written by the host (default 1920x1080)
  dpi.txt       optional, host DPI (96 = 100%; 120 when missing)
  firstboot.txt  present until the first boot has installed the drivers
  sealed.txt    written at the end of the first boot
  deps-done.txt  hash of the last dependency manifest that installed completely
  logs\guest.log
C:\VirtualDisplayDriver\vdd_settings.xml   modes of the virtual display, written by setup
```

The host attaches one read-only disk, found by drive letter scan:

- `\game\`: the game files.
- `\stage\`: `game.json` (`{"name": "...", "exe": "relative\\path.exe", "args": "..."}`), `deps\manifest.json` and one
  folder per dependency package.
- Root: the marker `gapbox-tools.txt` and current copies of the files above. Changed files are copied in at boot.

## Start order

1. Windows setup applies `unattend.template.xml`: account `player`, computer `GAPBOX`, no network pages,
   test signing on (the shared-memory driver is test-signed and loads only in this VM).
2. At first logon `launch-gapbox.vbs` starts the guest script, which adds itself to the Run key for later boots.
3. The first boot, which setup does once, installs the display, sound and controller drivers and powers off.
   Every later boot starts `gbshm`, `gapbox_capture.exe` and `gapbox_audio.exe`.
4. If `deps\manifest.json` exists, `deps-install.ps1 <manifest>` runs once per manifest version and its exit
   code is logged. Then a desktop shortcut for the game is made; it runs the dependency step again before the game.
5. The desktop stays open. The game starts only on `CMD:launch` or from the shortcut.

## Host commands on COM1

COM1 runs at 115200 8N1. Every guest log line is also written there.

| Command | Effect |
| --- | --- |
| `CMD:shutdown` | Stops everything running from the game folder and powers the VM off |
| `CMD:launch` | Installs dependencies and starts the game from `game.json` |
| `CMD:run <exe> [args]` | Starts a program from `C:\Gapbox\tools\` or the game folder only |
