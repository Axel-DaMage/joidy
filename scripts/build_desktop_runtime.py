#!/usr/bin/env python3
"""Stage native service runtimes for the Tauri release bundle."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
RUNTIME = DESKTOP / "src-tauri" / "runtime"
PYINSTALLER_VERSION = "6.19.0"
SERVICES = {
    "api": {
        "requirements": ROOT / "api" / "requirements.txt",
        "module": "main",
        "entrypoint": "api",
        "collect": ("models", "routers", "repositories", "services", "routers.integrations"),
    },
    "ai-service": {
        "requirements": ROOT / "ai-service" / "requirements.txt",
        "module": "main",
        "entrypoint": "api",
        "collect": ("clients",),
        "collect_all": ("numpy", "scipy", "sklearn"),
    },
    "worker": {
        "requirements": ROOT / "worker" / "requirements.txt",
        "module": "main",
        "entrypoint": "worker",
        "collect": ("tasks", "watchers"),
    },
}


def run(command: list[str], *, cwd: Path | None = None) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def npm_command(*args: str) -> list[str]:
    """Build an npm invocation that works on POSIX and Windows.

    On Windows npm is a ``.cmd`` shim; CreateProcess cannot execute the bare
    ``npm`` name (FileNotFoundError), so resolve the shim path explicitly.
    """
    executable = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if executable is None:
        executable = shutil.which("npm")
    if executable is None:
        raise RuntimeError("npm is required to build the desktop bundle")
    return [executable, *args]


def runtime_executable_name(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


def prepare_output() -> None:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    for generated in ("frontend", "pglite", "services"):
        path = RUNTIME / generated
        if path.exists():
            shutil.rmtree(path)
    for node_name in ("node", "node.exe"):
        node_path = RUNTIME / node_name
        if node_path.exists():
            node_path.unlink()
    (RUNTIME / "services").mkdir()


def stage_node_runtime() -> None:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node.js is required to build the desktop bundle")
    version = subprocess.check_output([node, "--version"], text=True).strip().lstrip("v")
    major, minor, *_ = (int(part) for part in version.split("."))
    if (major, minor) < (22, 19):
        raise RuntimeError(f"Node.js >=22.19 is required, found {version}")
    shutil.copy2(node, RUNTIME / runtime_executable_name("node"))


def stage_frontend() -> None:
    frontend = ROOT / "frontend"
    run(npm_command("ci", "--no-audit", "--no-fund"), cwd=frontend)
    run(npm_command("run", "build"), cwd=frontend)

    destination = RUNTIME / "frontend"
    destination.mkdir()
    shutil.copytree(frontend / "build", destination / "build")
    run(npm_command("prune", "--omit=dev", "--no-audit", "--no-fund"), cwd=frontend)
    shutil.copytree(frontend / "node_modules", destination / "node_modules")
    prune_musl_native_modules(destination / "node_modules")
    (destination / "start.mjs").write_text(
        "import { createInterface } from 'node:readline';\n"
        "await import('./build/index.js');\n"
        "const controlInput = createInterface({ input: process.stdin });\n"
        "controlInput.once('line', (line) => {\n"
        "  if (line.trim() === 'shutdown') process.exit(0);\n"
        "});\n"
        "controlInput.once('close', () => process.exit(0));\n",
        encoding="utf-8",
    )


def stage_pglite() -> None:
    spike = DESKTOP / "pglite-spike"
    run(npm_command("ci", "--no-audit", "--no-fund"), cwd=spike)
    destination = RUNTIME / "pglite"
    destination.mkdir()
    shutil.copytree(spike / "node_modules", destination / "node_modules")
    prune_musl_native_modules(destination / "node_modules")
    shutil.copytree(spike / "src", destination / "src")


def entrypoint_source(entrypoint: str, module: str) -> str:
    if entrypoint == "worker":
        return (
            "import asyncio\n"
            "import sys\n"
            "import threading\n"
            f"from {module} import main, request_shutdown\n"
            "if __name__ == '__main__':\n"
            "    loop = asyncio.new_event_loop()\n"
            "    asyncio.set_event_loop(loop)\n"
            "    threading.Thread(target=lambda: (sys.stdin.readline(), "
            "loop.call_soon_threadsafe(request_shutdown)), daemon=True).start()\n"
            "    loop.run_until_complete(main())\n"
            "    loop.close()\n"
        )
    return (
        "import os\n"
        "import sys\n"
        "import threading\n"
        "import uvicorn\n"
        f"from {module} import app\n"
        "if __name__ == '__main__':\n"
        "    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', "
        "port=int(os.environ['PORT']), workers=1, proxy_headers=False))\n"
        "    threading.Thread(target=lambda: (sys.stdin.readline(), "
        "setattr(server, 'should_exit', True)), daemon=True).start()\n"
        "    server.run()\n"
    )


def build_service(name: str, spec: dict, work_root: Path) -> None:
    service_dir = ROOT / name
    build_dir = work_root / name
    venv_dir = build_dir / "venv"
    build_dir.mkdir(parents=True)
    run([sys.executable, "-m", "venv", str(venv_dir)])
    python = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-r",
            str(spec["requirements"]),
            f"pyinstaller=={PYINSTALLER_VERSION}",
        ]
    )

    entrypoint = build_dir / "desktop_entry.py"
    entrypoint.write_text(entrypoint_source(spec["entrypoint"], spec["module"]), encoding="utf-8")
    args = [
        str(python),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        f"joidy-{name}",
        "--distpath",
        str(build_dir / "dist"),
        "--workpath",
        str(build_dir / "work"),
        "--specpath",
        str(build_dir),
        "--paths",
        str(service_dir),
    ]
    for package in spec.get("collect", ()):
        args.extend(("--collect-submodules", package))
    for package in spec.get("collect_all", ()):
        args.extend(("--collect-all", package))
    if name == "api":
        separator = ";" if os.name == "nt" else ":"
        args.extend(("--collect-submodules", "alembic"))
        args.extend(
            (
                "--add-data",
                f"{service_dir / 'alembic.ini'}{separator}.",
                "--add-data",
                f"{service_dir / 'alembic'}{separator}alembic",
            )
        )
    args.append(str(entrypoint))
    run(args, cwd=service_dir)

    built_dir = build_dir / "dist" / f"joidy-{name}"
    if not built_dir.is_dir():
        raise RuntimeError(f"PyInstaller did not produce the expected directory: {built_dir}")
    destination = RUNTIME / "services" / name
    shutil.copytree(built_dir, destination)
    executable = destination / runtime_executable_name(f"joidy-{name}")
    if not executable.is_file():
        raise RuntimeError(f"PyInstaller did not produce the expected executable: {executable}")


def prune_musl_native_modules(root: Path) -> None:
    """Drop musl-linked native bindings that cannot load on glibc systems.

    Packages such as lightningcss ship ``*-musl`` optional dependencies next
    to the ``*-gnu`` ones; npm installs both because it does not filter on
    libc. The musl ``.node`` binaries depend on ``libc.musl-*.so.1``, which
    does not exist on glibc runners, so linuxdeploy aborts the AppImage build
    with "Could not find dependency" while scanning the AppDir.
    """
    for path in root.rglob("*musl*"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.is_file() and is_elf(path):
            path.unlink()


def is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) == b"\x7fELF"
    except OSError:
        return False


def fixup_linux_rpaths() -> None:
    """Make bundled ELF sidecars self-contained for linuxdeploy.

    The AppImage bundler resolves the dependencies of every ELF file it finds
    in the AppDir — including the PyInstaller ``_internal`` payloads under
    ``runtime/services``. PyInstaller relies on the executable's RPATH for
    sibling lookups, which linuxdeploy's per-file resolver does not honour
    transitively, so it aborts with "Could not find dependency". Appending
    ``$ORIGIN``-relative entries keeps PyInstaller's own entries intact while
    letting each file resolve siblings on its own.
    """
    patchelf = shutil.which("patchelf")
    if patchelf is None or os.name == "nt":
        return
    extra = ("$ORIGIN", "$ORIGIN/_internal", "$ORIGIN/..", "$ORIGIN/../_internal")
    for path in RUNTIME.rglob("*"):
        if not path.is_file() or path.is_symlink() or not is_elf(path):
            continue
        printed = subprocess.run(
            [patchelf, "--print-rpath", str(path)],
            check=False,
            capture_output=True,
            text=True,
        ).stdout.strip()
        entries = [entry for entry in printed.split(":") if entry]
        merged = entries + [entry for entry in extra if entry not in entries]
        if merged != entries:
            subprocess.run(
                [patchelf, "--set-rpath", ":".join(merged), str(path)],
                check=False,
            )


def main() -> None:
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError(f"Python 3.12 is required to build service sidecars, found {platform.python_version()}")
    prepare_output()
    stage_node_runtime()
    stage_frontend()
    stage_pglite()
    with tempfile.TemporaryDirectory(prefix="joidy-desktop-runtime-") as temp:
        work_root = Path(temp)
        for service, spec in SERVICES.items():
            build_service(service, spec, work_root)
    fixup_linux_rpaths()
    print(f"Native desktop runtimes staged in {RUNTIME}")


if __name__ == "__main__":
    main()
