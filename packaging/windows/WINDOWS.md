# Windows installation

The public release runs on x64 Windows 10 or Windows 11 under the signed-in user account. Import, the contact sheet and the editor run locally. For the packaged application install the current Microsoft Visual C++ v14 x64 Redistributable from [Microsoft](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist).

1. Open the public Windows x64 MSI from this project's GitHub release. The package installs under `%LOCALAPPDATA%\Programs\Pracownia Pakon`.
2. Open **Pracownia Pakon (GitHub)** from Start. Choose a language and open or create your project. Film scans, imports and project files stay in the destination you choose.
3. For a connected Pakon scanner, the workstation also needs the correct model's x64 USB driver and the licensed OEM x86 scanner software, including the registered TLX COM server, scanner profiles and firmware, and the PTS interop assembly. Use your licensed installation media. The direct scanning bridge requires the 32-bit .NET Framework 4.x compiler at `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe`. See [the hardware guide](HARDWARE.md) for supported configurations.

The public MSI updates earlier public MSIs on the same account. Its **(GitHub)** menu entry distinguishes it from an existing machine-wide private installation. Remove the public application in Windows **Settings → Apps → Installed apps → Pracownia Pakon (GitHub)**. The application stores project files outside the installation directory. The application license is in `LICENSE`. The installed third-party terms are in `THIRD-PARTY-NOTICES.txt`.

To connect a Mac to this Windows scanner station, open **Skaner dla Maca (GitHub)** from Start. Follow the pairing instructions in the hardware guide.

## Building the MSI

Build the release executable and its matching notices from this repository's public source as described in the README. Use 64-bit CPython 3.12 on Windows for the packaging step. Its standard library supplies `msilib` and the executable build environment supplies PyInstaller.

```powershell
python packaging/windows/build_public_msi.py --exe ".\dist\Pracownia Pakon.exe" --notices ".\dist\THIRD-PARTY-NOTICES.txt"
```

The script packages the executable, project documentation and third-party notices into `dist/Pracownia-Pakon-1.5.2-Windows-x64.msi`. It prints the SHA-256 hash of the result.

Verify every file inside the MSI cabinet against the release inputs with the following command. The verifier extracts files into a temporary directory.

```powershell
python packaging/windows/verify_public_msi.py dist/Pracownia-Pakon-1.5.2-Windows-x64.msi --exe "./dist/Pracownia Pakon.exe" --notices "./dist/THIRD-PARTY-NOTICES.txt"
```
