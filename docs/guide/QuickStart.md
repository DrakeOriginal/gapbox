# Quick start

## Before you start

You need Windows 11 Pro, Enterprise or Education, hardware virtualization turned on in the BIOS, 8 GB of memory and
40 GB of free disk space. The [requirements](../../README.md#requirements) list the processors and graphics cards
that can run Gapbox and how to check your PC.

## Install

Download `GapboxSetup-<version>.exe` from the [latest release](https://github.com/drakeoriginal/gapbox/releases/latest)
and run it. For the portable version, extract the zip and run `Gapbox.exe`.

## First-time setup

Setup starts the first time you open Gapbox. It takes about 10 minutes on a fast connection. Keep
Gapbox open. If setup stops, open it again and run setup; it skips the steps it already finished, and the
Windows download picks up where it left off.

| Step | What happens |
| --- | --- |
| 1. This PC | Gapbox checks the Windows edition and version, virtualization, Hyper-V, memory, free space and the graphics card. It tells you what to change. |
| 2. Storage | You pick a drive with 40 GB free and set how big the sandbox disk may grow (64 GB and up, 128 GB by default). The disk is dynamic, so it only uses the space your games actually take, up to that size. Use an M.2 SSD or a SATA SSD: on a mechanical hard drive games are extremely slow. You can also leave the `images` and `sessions` folders out of Defender scans. Games then load faster, but Defender no longer scans those folders. |
| 3. Hyper-V | Gapbox turns on Hyper-V if it is off. Windows restarts once, and setup continues after you sign in. |
| 4. Download | Gapbox downloads the Windows 11 Enterprise LTSC 2024 evaluation (5.1 GB) from Microsoft and checks it. If you already have that exact file, click **Use my own Windows ISO** on the first page. |
| 5. Install | Windows is installed on the sandbox's base disk, with no network. |
| 6. First start | Windows starts once, installs drivers and common runtimes, and shuts down. |

## Play a game

1. On the **Library** page, click **Add game folder** and pick the game's folder. If the folder holds several
   programs, pick the one that starts the game.
2. Open the game and press **Start**. Allow administrator rights; Windows needs them to run a virtual machine.
3. The sandbox installs the runtimes the game needs and starts the game in the Gapbox window.

Press **Stop** or close Gapbox to shut the sandbox down. The Windows in the sandbox, with your saves, is kept for next
time. [Saves](Games.md#saves) explains what is backed up.
