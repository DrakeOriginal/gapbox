# Games, saves and controllers

## Adding a game

Open the **Library** page and click **Add game folder**. Pick the game's folder. If the folder holds several
programs, pick the one that starts the game.

Gapbox packs a copy of the folder into a read-only disc image (`game.iso`). Your original folder never changes. The
game cannot write into its own folder either, so a game that saves next to its `.exe` cannot save.

Each game needs free disk space of about its own size, plus its runtimes, plus 256 MB.

Games that need an online account, an online launcher or online anti-cheat do not work, because the sandbox has no
network adapter.

## Runtimes

Before a game starts, Gapbox checks which libraries its files need. It downloads the matching installers on your
PC and installs them in the sandbox. Every installer is checked against a pinned SHA-256 hash, on your PC and
again inside the sandbox before it runs.

Gapbox knows these runtimes:

| Runtime | Versions |
| --- | --- |
| Visual C++ | 2005, 2008, 2010, 2012, 2013 and 2015-2022, 32- and 64-bit |
| DirectX | End-User Runtime, June 2010 |
| .NET Framework | 3.5 and 4.8.1 |
| .NET Desktop Runtime | 6, 7, 8, 9 and 10, 32- and 64-bit |
| XNA Framework | 4.0 Refresh |
| OpenAL | 2.1 (Creative) |
| PhysX | Legacy System Software 9.13 |

A missing DLL outside this list is not installed. If a game reports one,
[report it privately](https://github.com/drakeoriginal/gapbox/security/advisories/new) with the DLL name and `guest.log`.

## Saves

All games share one Windows inside the sandbox. Settings, installed programs and saves stay there between sessions.

Gapbox also keeps a second disk, `saves.vhdx`, as a backup of the usual save folders. When a game ends or the
sandbox stops normally, the sandbox copies these folders onto it:

- `Documents`
- `Saved Games`
- `AppData`, without caches and temporary files

When a new Windows starts for the first time, it gets those three folders back once.

Saves in other places are not backed up. That covers the Windows registry, `C:\ProgramData` and any other folder.
They stay in the current Windows and are gone after **Start fresh** or **Rebuild Windows**. If the sandbox crashes
or you force it off, the sandbox skips the copy until the next normal stop.

Only a few games have exercised this backup so far. It covers the common save folders, but a game that keeps its
saves somewhere else will not have them backed up.

## Start fresh and the 90-day Windows

**Start fresh** on the **Play** page gives you a new Windows. Gapbox moves the current Windows disk to
`sessions\old-<date and time>` in the data folder. It does not delete it. Your games list and settings stay.

The sandbox runs the free 90-day Windows 11 Enterprise LTSC evaluation. The **Settings** page shows how many days
are left. **Rebuild Windows** there builds a new copy. After day 85, Gapbox does not start the sandbox until you
rebuild.

After **Start fresh** and after **Rebuild Windows**, the new Windows gets the backed-up save folders on its first
start.

## Copying files in

Put files in the `drop` folder inside the data folder before you press **Play**. In the sandbox, they show up in the
**From Host** folder on the desktop. **Open folder** on the **Settings** page opens the data folder.

## Controllers

Gapbox reads these controllers on your PC:

| Controller | Connection | Rumble |
| --- | --- | --- |
| Xbox and other XInput controllers | USB or wireless | Yes |
| DualSense | USB or Bluetooth | Yes |
| DualShock 4 | USB or Bluetooth | No |

Games in the sandbox see one Xbox 360 controller. Other controllers need a tool such as Steam Input on your PC.
**Controller** on the **Settings** page turns controller support off.

## Keyboard and mouse

Click the game picture to send your keyboard and mouse to the game. The Windows key goes to the game too.

| Key | Action |
| --- | --- |
| F11 | Fullscreen on or off |
| Esc | Leave fullscreen |
| Ctrl+Alt+End | Leave fullscreen and release the mouse |

The **Play** page also has **Fullscreen**, **Mute** and **Ctrl+Alt+Del** buttons.
