# Contributing

Bug reports, fixes and new entries for the runtime catalog are welcome. Please open an issue before you start on a
large change.

[Building from source](docs/Build.md) covers the tools you need, and the [design overview](docs/DesignOverview.md)
shows how the parts fit together.

## Pull requests

- Keep each pull request to one topic and say how you tested it.
- The virtual machine must never get a network adapter. Changes that let more data leave it need a good reason and
  an update to [Security](docs/Security.md).
- Python code targets 3.12 and uses only the standard library and PySide6. It has to pass `ruff check src tools`.
- PowerShell scripts have to run on Windows PowerShell 5.1.
- C and C++ code has to build with `tools\build-native.ps1`.
- Leave binaries, downloaded drivers, disk images, logs, keys and certificates out of commits.

## Runtime catalog

Game runtimes are listed in `src/deps/catalog.json`. Each entry needs the vendor's own download URL and the SHA-256
hash of the file.

Contributions are licensed under the [MIT License](LICENSE).
