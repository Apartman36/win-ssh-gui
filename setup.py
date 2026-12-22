"""Copy single-source CLI, MCP, and C# files into wheel package data on build."""
from pathlib import Path
import shutil
from setuptools import setup
from setuptools.command.build_py import build_py as _build_py


class build_py(_build_py):
    def run(self):
        super().run()
        root = Path(__file__).resolve().parent
        dest = Path(self.build_lib) / "win_ssh_gui" / "data"
        dest.mkdir(parents=True, exist_ok=True)
        for src in (
            root / "cli" / "win-ssh-gui",
            root / "mcp" / "win_ssh_gui_mcp.py",
            root / "windows" / "win-ssh-gui.cs",
        ):
            if not src.is_file():
                raise FileNotFoundError(f"Required package data source missing: {src}")
            shutil.copy2(src, dest / src.name)


setup(cmdclass={"build_py": build_py})
