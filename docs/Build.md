# Building from source

Gapbox consists of a Python app, a native viewer with helper programs for the virtual machine, and the PowerShell
scripts that run inside it.

## Repository layout

| Folder | Contents |
| --- | --- |
| `src/gapbox` | The app: runner, Host Compute Service calls, virtual machine document, disks, graphics card and game library |
| `src/gapbox/ui` | The window, its pages, fonts and icons |
| `src/deps` | Runtime scanner, the runtime catalog (`catalog.json`) and the disc image writer |
| `src/setup`, `src/winpe` | Guided setup: checks, Hyper-V, the Windows download and the base disk build |
| `src/guest` | Scripts and native helpers that run inside the virtual machine, and the shared-memory driver |
| `src/viewer`, `src/common` | The native viewer and the protocol headers it shares with the guest |
| `packaging` | App entry point, Inno Setup scripts, app manifest, version resource and the program icon (`gapbox.spec` is the older PyInstaller recipe) |
| `assets/branding` | Icon, logo, README art and the social preview card |
| `tools` | Build, release, signing and icon scripts |
| `docs` | User guide, security notes, design overview and this page |

## Tools

- 64-bit Windows 10 or 11, Pro or higher
- [Python 3.12](https://www.python.org/downloads/windows/)
- Visual Studio 2022 or its Build Tools, with the "Desktop development with C++" workload and a Windows 11 SDK
- [Inno Setup 6](https://jrsoftware.org/isinfo.php), for release builds only

## Running the app

```powershell
git clone https://github.com/drakeoriginal/gapbox.git
cd gapbox
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File tools\build-native.ps1
powershell -ExecutionPolicy Bypass -File tools\sign-driver.ps1
python src\gapbox\app.py
```

`build-native.ps1` writes `gapbox_viewer.exe`, `gapbox_capture.exe`, `gapbox_audio.exe` and the driver `gbshm.sys`
to `out\native`.

`sign-driver.ps1` signs the driver with a test certificate, which it creates on first use. The private key stays in
your Windows certificate store and cannot be exported. Only the virtual machine trusts this certificate.

## Building a release

```powershell
pip install nuitka
powershell -ExecutionPolicy Bypass -File tools\build-release.ps1
```

The script builds the native parts, signs the driver, compiles the app to native code with Nuitka
(`tools\build-app-nuitka.ps1`), checks that the built app starts, compiles `packaging\installer.iss` and writes the
installer, the portable zip and `SHA256SUMS.txt` to `out\release`. The version number comes from the `VERSION` file.

Release builds store `src/deps/catalog.json` and `src/setup/drivers.json` in a small encoded container
(`tools/encrypt_data.py`, read by `src/_gbxdata.py`). The source tree keeps them as plain JSON, and the app reads
either form.

`tools\build-release.ps1 -Check` builds nothing: it checks that the packaging inputs exist and that the installer
script compiles.

## Icons and artwork

`tools\generate_icons.py` renders every icon, logo and the social preview card from the drawings in `tools\icon`
into `packaging` and `assets\branding`. Run it with `--check` to confirm that every file exists and decodes.

## Checks

Pull requests are checked with `ruff check src tools`. The same workflow compiles the Python files and parses the
PowerShell scripts.
