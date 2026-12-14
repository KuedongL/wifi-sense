"""Build a fresh upload directory using only explicitly allowed source files."""

import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APK = ROOT.parent / "WiFi-Sense-System/android/app/build/outputs/apk/debug/app-debug.apk"


def bundle():
    target = Path(tempfile.mkdtemp(prefix="wifi-cloud-"))
    shutil.copyfile(ROOT / ".dockerignore", target / ".dockerignore")
    for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines():
        if not line.startswith("!") or line.endswith("/"):
            continue
        relative = line[1:]
        source = ROOT / relative
        if relative == "web/WiFiSense.apk":
            if not APK.exists():
                continue
            source = APK
        elif not source.resolve().is_relative_to(ROOT):
            raise ValueError(relative)
        dest = target / relative
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source, dest)
    return target


if __name__ == "__main__":
    print(bundle())
