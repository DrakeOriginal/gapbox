<p align="center">
  <a href="https://x.com/drakecoder"><img src="docs/img/author.png" alt="Made by @drakecoder. Follow on X" width="379"></a>
</p>

<p align="center">
  <img src="assets/branding/gapbox_icon.png" alt="Gapbox icon" width="220">
</p>

<h1 align="center">Gapbox</h1>

<h3 align="center">Play PC games you don't fully trust in a completely isolated Windows 11.</h3>

<p align="center">
  <a href="https://github.com/drakeoriginal/gapbox/releases/latest"><img src="https://img.shields.io/github/v/release/drakeoriginal/gapbox?label=release&color=5B4FC8&style=flat-square" alt="Latest release"></a>
  <a href="https://github.com/drakeoriginal/gapbox/releases"><img src="https://img.shields.io/github/downloads/drakeoriginal/gapbox/total?label=downloads&color=7B6FE0&style=flat-square" alt="Downloads"></a>
  <a href="#requirements"><img src="https://img.shields.io/badge/Windows%2011-tested-3E3591?style=flat-square&logo=windows11&logoColor=white" alt="Windows 11"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-9D93F0?style=flat-square" alt="License: MIT"></a>
</p>

<p align="center">
  <a href="#download">Download</a>
  &nbsp;&middot;&nbsp;
  <a href="#requirements">Requirements</a>
  &nbsp;&middot;&nbsp;
  <a href="docs/guide/README.md">Guide</a>
  &nbsp;&middot;&nbsp;
  <a href="#known-limits">Known limits</a>
  &nbsp;&middot;&nbsp;
  <a href="docs/Build.md">Build from source</a>
  &nbsp;&middot;&nbsp;
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <img src="docs/img/demo-virus.gif" alt="A fake &quot;Free Minecraft No Virus&quot; game runs inside Gapbox. A virus bursts out of it and slams the walls of the sealed box again and again, while a counter on the box ticks up to 30 blocked escapes. Nothing reaches the Windows desktop, and Start fresh wipes the virus away." width="720">
</p>

<p align="center"><sub>A harmless test program that acts like malware, recorded inside Gapbox. 0 of its 7 attacks reached the real PC.</sub></p>

## What it is

Gapbox runs PC games inside a second Windows 11 on your PC, called the sandbox. The sandbox has no network adapter,
so a game inside it cannot reach the internet or your home network. It also cannot see your files. Games still draw
on your real graphics card, because Windows shares the card with the sandbox. Games that need an online account,
an online launcher or online anti-cheat do not work.

Gapbox is free and open source under the MIT license. All of its code is in this repository, and
[Building from source](docs/Build.md) shows how to build it yourself.

> [!NOTE]
> Download Gapbox only from the [Releases page](https://github.com/drakeoriginal/gapbox/releases) of this
> repository. There is no other website.

## Features

### Safety

Nothing inside the sandbox can reach a network, because it has no adapter at all. Gapbox counts the adapters at
every start and writes the number to the log, so you can check for yourself. The game also runs from a read-only
copy of your folder, so it cannot change your original files, or even write inside its own folder. Everything that
goes in arrives on read-only disc images, and your PC never opens the sandbox's own disks.

### Playing

Games run on your real graphics card, using the NVIDIA, AMD or Intel driver you already have. Sound comes out of
your PC as usual. Click the game picture and your keyboard and mouse go to the game; click away and you get them
back. Xbox controllers, the DualSense and the DualShock 4 all work, though the DualShock 4 has no rumble.

### Games and runtimes

Point Gapbox at a game's folder and press Play. If the folder holds more than one program, you choose which one
starts the game. Before it runs, Gapbox works out which runtimes the game needs (Visual C++, DirectX, .NET, XNA,
OpenAL, PhysX), downloads them on your PC, and checks every file against a pinned SHA-256 hash. Anything you leave
in the drop folder shows up on the sandbox's desktop.

### Saves

Your games share one Windows inside the sandbox, so settings and saves carry from one session to the next. When a
game closes or the sandbox stops, Gapbox copies Documents, Saved Games and AppData onto a separate saves disk; if
you rebuild Windows later, those folders come back. Saves kept anywhere else are not copied. The Start fresh button
hands you a clean Windows and keeps the old one aside, in case you want it back.

## Download

| Version | Released | Download | Size |
| --- | --- | --- | --- |
| **1.0.3** | 2026-12-12 | Installer: [GapboxSetup-1.0.3.exe](https://github.com/drakeoriginal/gapbox/releases/download/v1.0.3/GapboxSetup-1.0.3.exe) | 21.4 MB |
| | | Portable: [Gapbox-1.0.3-portable.zip](https://github.com/drakeoriginal/gapbox/releases/download/v1.0.3/Gapbox-1.0.3-portable.zip) | 29.7 MB |

Older versions are on the [Releases page](https://github.com/drakeoriginal/gapbox/releases). The
[changelog](CHANGELOG.md) lists what changed.

The installer is not code-signed yet, so Windows SmartScreen may say the publisher is unknown. Click **More info**,
then **Run anyway**. To check your download, run `Get-FileHash GapboxSetup-1.0.3.exe` in PowerShell and compare the
result with `SHA256SUMS.txt` on the Releases page.

If Gapbox is useful to you, a star on this repository helps other people find it.

> [!WARNING]
> Gapbox includes no Windows and no games. Setup downloads the Windows 11 Enterprise LTSC evaluation from
> Microsoft, and Microsoft's license terms apply to it.

## Install

1. Run **GapboxSetup-1.0.3.exe**. For the portable version, extract the zip and run `Gapbox.exe`.
2. Open Gapbox. The first-time setup checks your PC, turns on Hyper-V and builds the sandbox. It takes about 10
   minutes on a fast connection. If Hyper-V is off, Windows restarts once.
3. On the **Library** page, click **Add game folder** and pick the game's folder. Open it and press
   **Start** to boot the sandbox.

The [quick start](docs/guide/QuickStart.md) explains each setup step.

## Requirements

| | Minimum | Recommended |
| --- | --- | --- |
| Windows | Windows 11 Pro, Enterprise or Education, 64-bit | Windows 11 Pro with current updates |
| Processor | Any processor Windows 11 supports, for example Intel Core i3-8100 or AMD Ryzen 5 2600 | 6 cores and 12 threads, for example Intel Core i5-12400 or AMD Ryzen 5 5600 |
| Graphics | NVIDIA GeForce GTX 900 series (GTX 950), AMD Radeon R7/R9 200 series (R7 260) or Intel HD Graphics 500 series (HD 530) | A card that meets the game's own requirements, with a current driver |
| Memory | 8 GB (the sandbox gets 4 GB) | 16 GB or more (the sandbox gets up to half, at most 16 GB) |
| Storage | 40 GB free to start; the sandbox disk grows as you install games | An M.2 or SATA SSD |

What these parts need to do:

- Processor: Hyper-V needs hardware virtualization with second-level address translation (Intel VT-x with EPT,
  or AMD-V with RVI). You turn it on in the BIOS or UEFI settings. Every processor on Windows 11's
  supported list has it.
- Graphics: the driver must let Windows share the card with a virtual machine (WDDM 2.5 or newer). The cards
  above are the oldest families Microsoft lists for this kind of sharing. Without such a card, games fall back to
  slow software graphics.
- Storage: setup asks which drive to use and how big the sandbox disk may grow (64 GB and up, 128 GB by default).
  The disk is dynamic, so it only takes the space your games actually use, up to that size; raise it later from
  Settings and apply it with Rebuild Windows. Put the sandbox on an M.2 SSD or a SATA SSD. On a mechanical hard
  drive games are extremely slow, because Windows and the game both run from this one disk.
- Windows edition: Windows Home has no Hyper-V and cannot run Gapbox. Windows 10 version 2004 or newer passes
  setup's checks, but Gapbox is tested only on Windows 11.

The example chips are only the oldest Microsoft still supports in each family. Anything newer works.

### Check your PC

1. Edition: open Settings > System > About and look at "Edition".
2. Virtualization: open Task Manager > Performance > CPU. It should say "Virtualization: Enabled". If it says
   Disabled, turn on Intel VT-x or AMD SVM Mode in the BIOS.
3. Graphics driver: press Win+R, type `dxdiag` and open the Display tab. "Driver Model" should be WDDM 2.5 or
   higher.

Gapbox's setup runs the same checks and tells you what to change.

## Known limits

- Games that need an online account, an online launcher or online anti-cheat do not work.
- Gapbox is tested on one PC, an AMD CPU with 3D cache and a 4000-series NVIDIA card, with a few games. It is
  untested on laptops with two graphics chips.
- A game cannot write into its own folder. A game that saves next to its `.exe` cannot save.
- The save backup covers only Documents, Saved Games and AppData. Saves in the registry or other folders stay in
  the current Windows only.
- Controllers other than Xbox, DualSense and DualShock 4 need a tool such as Steam Input.
- Runtimes outside Gapbox's list are not installed. If a game reports a missing DLL,
  [report it privately](https://github.com/drakeoriginal/gapbox/security/advisories/new).
- The Windows in the sandbox is a 90-day evaluation. After day 85, Gapbox asks you to rebuild it in Settings.

## How it works

1. You press **Start**. Gapbox finds the runtimes the game needs, downloads them on your PC and checks them.
2. Gapbox packs the game and its runtimes into a read-only disc image (`game.iso`). Your settings and the drop
   folder go on a second one (`config.iso`), the graphics driver files on a third.
3. Gapbox starts the sandbox: a Hyper-V virtual machine with no network adapter. It uses `computecore.dll`, the
   same Windows component that Windows Sandbox uses. Gapbox adds no hypervisor or kernel driver to your PC.
4. Windows shares your graphics card with the sandbox through GPU paravirtualization (GPU-PV). The sandbox loads
   your PC's own graphics driver from the disc image.
5. Inside the sandbox, Gapbox installs the runtimes and starts the game.
6. The picture reaches the Gapbox window through shared memory. Sound comes out on your PC. Your keyboard, mouse
   and controller go to the game.

## Security

Gapbox lowers the risk of running a game you are unsure about. It does not make known malware safe. A bug in
Hyper-V or in the graphics driver could let code break out, so keep Windows and the driver up to date.
[docs/Security.md](docs/Security.md) lists each way data moves between your PC and the sandbox.

Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## Documentation

| Guide | What it covers |
| --- | --- |
| [Quick start](docs/guide/QuickStart.md) | Install, first-time setup, your first game |
| [Games, saves and controllers](docs/guide/Games.md) | Adding games, runtimes, saves, Start fresh, controls |
| [Troubleshooting](docs/guide/Troubleshoot.md) | Common problems, log files, starting over |
| [Security](docs/Security.md) | What the sandbox protects against and what it does not |
| [Building from source](docs/Build.md) | Tools, repository layout, building the app and a release |
| [Design overview](docs/DesignOverview.md) | How the window, the runner, the sandbox and the viewer fit together |

Found a bug? [Report it privately](https://github.com/drakeoriginal/gapbox/security/advisories/new) with your Windows version, graphics card
and the log lines from around the problem. Reports are seen only by the maintainer.

## License

Gapbox uses the [MIT License](LICENSE). Bug reports, fixes and new runtime catalog entries are welcome; see
[CONTRIBUTING.md](CONTRIBUTING.md). [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) lists the bundled
and downloaded components. Gapbox is not affiliated with Microsoft. Windows and Hyper-V are
trademarks of Microsoft.
