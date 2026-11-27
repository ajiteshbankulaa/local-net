"""Open the local operating system's folder chooser."""

import json
import subprocess
import sys

from .runtime import HIDDEN


def choose_folder():
    try:
        result = subprocess.run([sys.executable, "-m", "harness.folder_picker"],
                                capture_output=True, timeout=120, creationflags=HIDDEN)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("The folder picker timed out. Open it again when ready.") from exc
    if result.returncode:
        raise ValueError("The system folder picker is unavailable. Use Import folder to select files in your browser.")
    return json.loads(result.stdout)


if __name__ == "__main__":
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        print(json.dumps(filedialog.askdirectory(parent=root, title="Attach a folder to Local Net", mustexist=True)))
    finally:
        root.destroy()
