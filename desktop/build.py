"""Run in a clean virtual environment on the target operating system."""

from pathlib import Path
import sys
import subprocess

from PIL import Image

root = Path(__file__).resolve().parents[1]
out = root / "build" / "desktop"
out.mkdir(parents=True, exist_ok=True)
icon = out / ("swarm.icns" if sys.platform == "darwin" else "swarm.ico")
Image.open(root / "desktop" / "icon.png").save(icon)
subprocess.run(
    [
        sys.executable,
        "-m",
        "PyInstaller",
        "--windowed",
        "--name",
        "Ant Swarm Studio",
        "--noupx",
        "--icon",
        str(icon),
        "--paths",
        str(root),
        "--add-data",
        str(root / "ant_swarm/studio_ui") + ":ant_swarm/studio_ui",
        "--add-data",
        str(root / "LICENSE") + ":.",
        "--specpath",
        "build/desktop",
        "--osx-bundle-identifier",
        "io.github.andycycle.antswarm",
        *sys.argv[1:],
        "desktop/launch.py",
    ],
    cwd=root,
    check=True,
)
