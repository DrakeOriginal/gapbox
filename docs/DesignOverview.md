# Design overview

Gapbox runs a game in a Windows 11 virtual machine without a network adapter and shows it in a window on the PC.

```
Gapbox window (no administrator rights)
   |  run\control.cmd    commands to the runner
   |  run\state.json     status from the runner
   v
Runner (administrator rights)
   |  prepares the disks, starts the virtual machine and the viewer
   v
Virtual machine                        Viewer, inside the Gapbox window
   Windows disk                           shows frames from shared memory
   game disc, read-only                   plays the sound
   settings and driver discs, read-only   sends keyboard, mouse and controller input
   saves disk
   shared graphics card
```

- The window (`src/gapbox/ui`) edits `config.json`, writes commands and shows the status.
- The runner (`src/gapbox/runner.py`) is the only part with administrator rights. It creates the virtual machine
  with the Host Compute Service, the Windows API that Windows Sandbox is built on. If the runner stops, Windows ends
  the virtual machine too.
- The viewer (`src/viewer`) is a separate program. The window embeds its picture.
- The guest script (`src/guest/gapbox-guest.ps1`) starts when the virtual machine signs in. It sets up the display
  and controller drivers, installs runtimes and starts the game.

## Channels

[Security](Security.md) lists every way data moves between the PC and the virtual machine.

Video uses a region of shared memory. The guest writes uncompressed frames and the viewer reads them. The layout is
in `src/guest/native/ring.h`.

Input and sound use two Hyper-V sockets, port 0x1711 for input and 0x1712 for sound. The packet formats are in
`src/common/proto.h` and `src/guest/native/hva_proto.h`.

Log lines and commands use a named pipe connected to the serial port COM1.

## Graphics card

GPU paravirtualization shares the graphics card with the virtual machine. The runner adds the card after the virtual
machine has started. It first asks Windows to mirror every suitable card, and if that fails it names them one by
one.

Windows in the virtual machine loads the same driver as the PC from `C:\Windows\System32\HostDriverStore`. The
runner puts the PC's driver files on a read-only driver disc, builds it again when the driver on the PC changes, and
the guest script copies them into place.

## Disks

The PC never opens a virtual machine disk as a drive; it only hands the files to the virtual machine. The clean
Windows on `images\base.vhdx` is built by Windows PE inside a setup virtual machine, also without a network.

| Drive | File | Contents |
| --- | --- | --- |
| Windows disk | `sessions\main\os.vhdx` | A differencing disk on top of `images\base.vhdx`, kept between sessions |
| Game disc | `images\game.iso` | Read-only: the game, its runtimes and the guest tools |
| Settings disc | `images\config.iso` | Read-only: display settings, the drop folder and saves going back in |
| Saves disk | `saves\saves.vhdx` | Documents, Saved Games and AppData, written by the guest at every stop |
| Driver disc | `images\gpu-drivers.iso` | Read-only: the PC's graphics driver files |

The base disk is never written after setup. Start fresh moves the Windows disk aside and creates a new one; the saves
disk is not touched, so the new Windows gets the saves back on its first start.

The game disc is built again when its content changes.

| Path on the game disc | Contents |
| --- | --- |
| `\game` | A copy of the game folder |
| `\stage\game.json` | Name, program and arguments of the game |
| `\stage\deps` | Installers for the runtimes and a manifest |
| `\` | Guest script and tools, copied to `C:\Gapbox` at sign-in |

## Rebuilding Windows

The Windows evaluation ends after 90 days. After 85 days Gapbox asks you to rebuild Windows before it starts the
virtual machine. The saves are already on the saves disk, so the rebuild replaces only the base and the Windows disk;
the old Windows disk is moved aside, not deleted.

During its first start, a new image installs the drivers and common runtimes and shuts down. The guest script also
hides the test mode and evaluation text in the corner of the desktop by editing the virtual machine's copy of
`shell32.dll.mui`. This does not extend the evaluation.

## Data folder

The default is `%ProgramData%\Gapbox`.

| Path | Contents |
| --- | --- |
| `config.json` | Settings and the game list |
| `images` | The clean Windows image and the game, settings and driver discs |
| `sessions\main` | The Windows disk |
| `sessions\old-*` | Windows disks that were moved aside |
| `saves` | The saves disk |
| `drop` | Files to copy to the desktop of the virtual machine |
| `stage` | Runtimes for the current game |
| `run` | Commands, status and the last virtual machine configuration |
| `logs` | Log files; crash dumps stay inside the virtual machine |
| `secrets` | Password of the account in the virtual machine, readable by administrators and SYSTEM only |

## Testing the runner

`python src\gapbox\runner.py --dry-run --data-dir <folder>` prints the virtual machine configuration, the graphics
card request and the viewer command. It starts nothing and needs no administrator rights.
