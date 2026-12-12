# Troubleshooting

| Problem | What to do |
| --- | --- |
| Setup says Windows does not include Hyper-V | Windows Home has no Hyper-V. Gapbox needs Pro, Enterprise or Education. |
| Setup says CPU virtualization is off | Turn on Intel VT-x or AMD-V (often called SVM Mode) in the BIOS or UEFI settings. |
| Setup says there is no supported graphics card | Games then run with slow software graphics. Install the current driver for your NVIDIA, AMD or Intel card. See the [requirements](../../README.md#requirements). |
| The Windows download stops | Check the connection and free space, then press **Try again**; it resumes. Some company networks and VPNs block Microsoft's servers. |
| Building the sandbox fails | Press **Try again**. If it fails twice, open an issue with the logs. |
| Only a little memory is free | Close other programs. Gapbox wants about 3 GB free with 8 GB installed, 6 GB with 16 GB, 8 GB above that. |
| "Graphics card not attached" | The sandbox runs with a software display. Update the graphics driver, then press **Restart**. `runner.log` shows the reason. |
| The picture is black or very slow | Update the graphics driver and restart the sandbox. If it stays black, set Graphics to **Software only** in Settings to check whether the driver is the cause. |
| A DLL is missing | Gapbox's runtime list does not cover it yet. Open an issue with the DLL name and `guest.log`. |
| The controller does not work | Check that Controller is on in Settings and that it is a [supported controller](Games.md#controllers). Click the game picture to give it focus. |

## Logs

**Open logs** on the Settings page opens the log folder.

| File | Contents |
| --- | --- |
| `runner.log` | Starting and stopping the sandbox, graphics card sharing |
| `guest.log` | Runtimes, drivers, saves and game starts inside the sandbox |
| `viewer.log` | Picture, sound and input |
| `crash.log` | Sessions that ended unexpectedly |

When a game crashes, `guest.log` notes it. Crash dumps, when Windows writes them, stay inside the sandbox in
`C:\Gapbox\logs\dumps`.

## Starting over

**Start fresh** on the Play page gives you a new Windows in the sandbox and keeps the games list and settings. To
run setup again from the start, close Gapbox and move the data folder somewhere else. The saves disk moves with it.

## Reporting a problem

[Report it privately](https://github.com/drakeoriginal/gapbox/security/advisories/new) with your Windows version, graphics card, Gapbox
version and the log lines from around the problem. Do not attach game files or license keys. A crash dump holds part
of the game's memory, so share one only when asked.
