# Security

## What the sandbox does

The sandbox is a Hyper-V virtual machine with no network adapter. Software inside it cannot connect to the
internet, your local network or services on your PC. At every start, Gapbox counts the network adapters inside the
sandbox and writes the number to `guest.log`.

Data moves between your PC and the sandbox only in these ways:

| Channel | Direction | Contents |
| --- | --- | --- |
| Game disc | PC to sandbox, read-only | A copy of the game, its runtimes and the guest tools |
| Settings disc | PC to sandbox, read-only | Display settings, files from the drop folder, saves going back into a new Windows |
| Driver disc | PC to sandbox, read-only | The graphics driver files from your PC |
| Saves disk | Inside the sandbox only | Copies of Documents, Saved Games and AppData; the PC never opens it |
| Shared memory | Sandbox to PC | The picture |
| Hyper-V socket | Both | Keyboard, mouse and controller input, sound, rumble and control messages |
| Serial port | Both | Log lines from the sandbox and commands to it |

Your PC never opens a sandbox disk as a drive. It only hands the disk files and read-only discs to the sandbox, so
Windows on your PC never reads what a game writes inside. Crash dumps stay inside the sandbox.

Games run from a read-only copy, so they cannot change the original folder. Gapbox downloads runtimes on your PC
from fixed addresses. It checks each file against a pinned SHA-256 hash on your PC, and the sandbox checks the
hash again before it installs the file.

Each installation has its own random password for the account inside the sandbox. Gapbox keeps it in a folder that
only administrators of the PC can read.

## Limits

Gapbox lowers the risk of running a game you are unsure about. It does not make known malware safe to run.

- A flaw in Hyper-V or in the graphics driver could let code escape from the sandbox. Keep Windows and the
  graphics driver up to date. Setting Graphics to software only, on the Settings page, takes the graphics driver out
  of the picture.
- All games share one Windows. Anything a game changes there can affect the games you run after it, until you press
  Start fresh.
- Microsoft Defender and Smart App Control are off inside the sandbox, because they cannot update there. The
  protection on your PC stays on.
- The part of Gapbox that runs the sandbox has administrator rights on your PC.

Setup can leave the `images` and `sessions` folders out of Defender scans on your PC. This is optional.

## Reporting a vulnerability

Report security problems through
[private vulnerability reporting](https://github.com/drakeoriginal/gapbox/security/advisories/new) and not in a
public issue. See [SECURITY.md](../SECURITY.md) for what to include.
