# Changelog

## 1.0.3

- One window like an emulator: a top bar with the live status and the tabs, one row of controls, and the game
  edge to edge below it.
- No more black bars beside the game. The new default screen size, Fit window, gives Windows in the sandbox
  exactly the size of the game area, and the window keeps that shape while you resize it.
- Pick the sandbox's screen size right on the Play page: Fit window, the size of your screen, or 720p up to 4K.
  A change while the sandbox runs is used at the next Restart.

## 1.0.2

- Redesigned the setup wizard and the main window: clearer headings, steadier spacing and sizing, a two-column
  setup layout, and tidied wording throughout.
- Fixed host desktop freezes when a game hangs the sandbox's graphics. 1.0.1 stopped raising the sandbox's GPU
  hang timeout to 60 s but left the raised value on sandboxes made earlier. The sandbox now removes it and restarts
  once, so a hang clears in about 2 s again.

## 1.0.1

- Setup now asks how big the sandbox disk may grow: 64 GB and up, 128 GB by default. The disk is dynamic, so it
  only uses the space your games actually take, up to that size. Raise it later from Settings and apply it with
  Rebuild Windows.
- Setup and the requirements say to put the sandbox on an M.2 or SATA SSD. On a mechanical hard drive games are
  extremely slow, because Windows and the game both run from this one disk.
- A game that hangs the sandbox's graphics no longer freezes the host desktop while Windows recovers it.

## 1.0.0

- First stable release, shipped as a compiled native build (installer and portable zip).
- The Start fresh dialog now says which saves come back (Documents, Saved Games and AppData). It used to say none did.
- README and guides rewritten in plain words and checked against the code. The requirements list example processors
  and graphics cards and say what each part must support.
- Author badge at the top of the README; new social preview text

## 0.3.0

- Faster first-run setup: about 10 minutes measured on a fast connection, including the runtimes games need
  - The Windows image downloads over 16 connections and is hashed while it downloads, with no second pass
  - Drivers and runtimes download while the Windows image downloads
  - Windows PE gets more CPUs and memory to install Windows
  - No first sign-in animation inside the virtual machine
  - DirectX installs while the Visual C++ and .NET runtimes install
- The setup log records how long each stage took
- New technical README: how Gapbox differs from other virtual machines, the feature list and the security model
- Guides checked against the code; setup times now come from a measured run
- Security policy and code of conduct
- Packaging files moved to `packaging/`, artwork to `assets/branding/`

## 0.2.0

- New app icon and logo, redrawn as sharp vector art at every size
- New project page: a rewritten README with a download table, and a shorter guide in three pages
- Clearer wording in setup, the installer, the app and the docs
- Setup names the Hyper-V step on its own page, and the progress page keeps its buttons under the text
- The virtual machine's disks are never attached to the host
- The uninstaller also offers to remove a data folder that was moved to another drive
- Fixed: a message box or launcher dialog inside the virtual machine was stretched over the whole picture
- Fixed: a game ended with Stop was logged as a crash

## 0.1.0

First release.

- Windows 11 virtual machine without a network adapter, running on Hyper-V
- Setup that checks the PC, turns on Hyper-V, downloads Windows from Microsoft and builds the virtual machine
- Game window with graphics acceleration, sound, keyboard, mouse and controller input
- Game library with read-only copies of the game folders
- Detection and offline installation of the runtimes a game needs
- One Windows disk that keeps saves between sessions, and Start fresh to replace it
- Installer and portable zip
