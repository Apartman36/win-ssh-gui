"""Copy CLI, MCP shim, and modular C# listener files into wheel package data on build."""
from pathlib import Path
import shutil
from setuptools import setup
from setuptools.command.build_py import build_py as _build_py

REQUIRED_CS_FILES = (
    "Program.cs",
    "ProtocolAuth.cs",
    "WindowManager.cs",
    "CaptureAndSoM.cs",
    "InputSend.cs",
    "UiaTree.cs",
)


class build_py(_build_py):
    def run(self):
        super().run()
        root = Path(__file__).resolve().parent
        dest = Path(self.build_lib) / "win_ssh_gui" / "data"
        dest.mkdir(parents=True, exist_ok=True)
        for src in (
            root / "cli" / "win-ssh-gui",
            root / "mcp" / "win_ssh_gui_mcp.py",
        ):
            if not src.is_file():
                raise FileNotFoundError(f"Required package data source missing: {src}")
            shutil.copy2(src, dest / src.name)

        win_dest = dest / "windows"
        win_dest.mkdir(parents=True, exist_ok=True)
        win_src_dir = root / "windows"
        for cs_name in REQUIRED_CS_FILES:
            src = win_src_dir / cs_name
            if not src.is_file():
                raise FileNotFoundError(f"Required C# source missing: {src}")
            shutil.copy2(src, win_dest / cs_name)


setup(cmdclass={"build_py": build_py})
