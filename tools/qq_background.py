"""Open an existing client once on interactive sign-in. No installer or account login."""

import json
import os
import subprocess
import sys
from pathlib import Path


def launch(folder):
    folder = Path(folder).resolve(strict=True)
    launcher = folder / "launcher.bat"
    if not launcher.is_file() or not (folder / "node.exe").is_file():
        raise ValueError("Missing installed launcher")
    if (
        json.loads((folder / "config/runtime.json").read_text("utf-8-sig")).get(
            "hookAutoLoad"
        )
        is not False
    ):
        raise ValueError("Check account selection before starting")
    # The original batch runs node from its working directory. Never supply QQ credentials.
    env = os.environ.copy()
    env["CASPER_LAUNCHER_DIR"] = str(folder)
    flags = subprocess.CREATE_NO_WINDOW
    shell = Path(os.environ["SystemRoot"]) / "System32"
    probe = subprocess.run(
        [
            shell / "WindowsPowerShell/v1.0/powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            """$ErrorActionPreference='Stop'
         $node=Join-Path $env:CASPER_LAUNCHER_DIR 'node.exe'
         if (Get-CimInstance Win32_Process -Filter "Name='node.exe'" |
             Where-Object { $_.ExecutablePath -eq $node }) {exit 10}
         if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
             Where-Object { $_.Port -in 3000,3001 }) {exit 11}
         exit 0""",
        ],
        creationflags=flags,
        env=env,
        check=False,
    )
    if probe.returncode == 10:
        return "already running"
    probe.check_returncode()
    with subprocess.Popen(
        [shell / "cmd.exe", "/d", "/c", "launcher.bat"],
        cwd=folder,
        creationflags=flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        process.wait()
    return "exited"


if __name__ == "__main__":
    import ctypes

    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\CasperQQLogin")
    if not handle or ctypes.windll.kernel32.GetLastError() == 183:
        sys.exit(0)
    state = Path(__file__).resolve().parents[1] / "data/runtime/qq-start.txt"
    state.parent.mkdir(exist_ok=True, parents=True)
    try:
        state.write_text("starting", encoding="ascii")
        state.write_text(launch(sys.argv[1]), encoding="ascii")
    except Exception as error:
        state.write_text(type(error).__name__, encoding="ascii")
        raise
