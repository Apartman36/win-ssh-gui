#!/bin/bash -eu

# Build pure-Python Atheris fuzz targets into $OUT with zero network downloads.
for fuzzer in "$SRC"/win-ssh-gui/fuzz/fuzz_*.py; do
  compile_python_fuzzer "$fuzzer" \
    --paths="$SRC/win-ssh-gui:$SRC/win-ssh-gui/mcp" \
    --hidden-import=win_ssh_gui.recipes \
    --hidden-import=win_ssh_gui.mcp \
    --hidden-import=win_ssh_gui.mcp.schemas \
    --hidden-import=win_ssh_gui.mcp.coord_space \
    --hidden-import=win_ssh_gui.mcp.targets \
    --hidden-import=win_ssh_gui.mcp.uia_cache \
    --hidden-import=win_ssh_gui.mcp.handlers \
    --hidden-import=win_ssh_gui.mcp.server \
    --hidden-import=win_ssh_gui_mcp
done
