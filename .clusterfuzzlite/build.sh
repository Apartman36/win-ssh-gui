#!/bin/bash -eu

# Build pure-Python Atheris fuzz targets into $OUT with zero network downloads.
for fuzzer in "$SRC"/win-ssh-gui/fuzz/fuzz_*.py; do
  compile_python_fuzzer "$fuzzer" \
    --paths="$SRC/win-ssh-gui:$SRC/win-ssh-gui/mcp" \
    --hidden-import=win_ssh_gui.recipes \
    --hidden-import=win_ssh_gui_mcp
done
