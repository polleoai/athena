# athena-python.sh: athena_python prints the interpreter Athena's scripts run
# Python with, chosen as the plugin's pythonCmd() chooses (#188,
# src/athena/python-resolver.js): the first of ATHENA_PYTHON,
# ~/.athena/venv/bin/python, python3.13, python3.12, python3.11, python3 that
# runs Python >= 3.11 with pydantic; else ATHENA_PYTHON or plain python3, whose
# own error is then the one shown. Probed with the same arguments as the
# plugin's probe (no -I: kb itself runs without it, so a --user install counts).
# A venv whose base python an upgrade removed still exists as a file, so it is
# probed, never just tested for existence.
athena_python_works() {
  ( cd / && "$1" -c 'import sys; assert sys.version_info >= (3, 11); import pydantic' ) >/dev/null 2>&1
}
athena_python() {
  local c
  for c in ${ATHENA_PYTHON:+"$ATHENA_PYTHON"} "$HOME/.athena/venv/bin/python" python3.13 python3.12 python3.11 python3; do
    case "$c" in
      /*) [ -x "$c" ] || continue ;;
      *) command -v "$c" >/dev/null 2>&1 || continue ;;
    esac
    athena_python_works "$c" && { echo "$c"; return 0; }
  done
  echo "${ATHENA_PYTHON:-python3}"
}
