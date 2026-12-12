# Third-party notices

Gapbox uses the components below, which keep their own licenses. Drivers and Windows are not part of this
repository or the release. Setup downloads them from the sources listed here.

| Component | Use | License | Source |
| --- | --- | --- | --- |
| Python 3.12 | Runtime, included in the release | PSF License 2.0 | https://www.python.org/ |
| Qt 6 and PySide6 | Interface, included in the release | LGPL-3.0 | https://www.qt.io/qt-for-python |
| PyInstaller | Packages the release, which contains its bootloader | GPL-2.0 with bootloader exception | https://pyinstaller.org/ |
| Inno Setup | Builds the installer, which contains its setup program | Inno Setup License | https://jrsoftware.org/isinfo.php |
| IBM Plex Sans and IBM Plex Mono | Interface fonts, included in the release | SIL Open Font License 1.1 | https://github.com/IBM/plex |
| DotGothic16 | Wordmark font, included in the release | SIL Open Font License 1.1 | https://github.com/fontworks-fonts/DotGothic16 |
| ViGEmBus 1.22.0 | Virtual controller driver, downloaded | BSD-3-Clause | https://github.com/nefarius/ViGEmBus |
| Virtual Display Driver 26.12.3 | Virtual monitor, downloaded | MIT | https://github.com/VirtualDrivers/Virtual-Display-Driver |
| Virtual Audio Driver 25.7.14 | Virtual sound device, downloaded | MIT | https://github.com/VirtualDrivers/Virtual-Audio-Driver |
| Windows 11 Enterprise LTSC evaluation | Operating system of the virtual machine, downloaded | Microsoft evaluation license | https://www.microsoft.com/evalcenter |

## Qt and PySide6

Qt and PySide6 are used under the GNU Lesser General Public License, version 3. The release contains them as
separate, unmodified libraries that you can replace with your own build. The source code is available from
https://download.qt.io/.

## Fonts

The license of each font is in `src/gapbox/ui/fonts/`.

## Windows and game runtimes

Setup downloads the Windows evaluation from Microsoft, and Microsoft's license terms apply to it, including the time
limit. Game runtimes (the Visual C++ Redistributable, DirectX, .NET, XNA Framework, OpenAL and PhysX legacy) are
downloaded from their vendors under the vendors' terms and are not part of the release.
