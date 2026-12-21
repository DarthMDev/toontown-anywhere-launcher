"""Set the launcher's version (tauri.conf.json and Cargo.toml) from a release tag: python tools/set_version.py 0.2.0
The updater compares the installed launcher's version with latest.json, so a release's files must carry the tag's version."""
import json
import os
import re
import sys

ver = sys.argv[1].strip().lstrip("v")
if not re.fullmatch(r"\d+\.\d+\.\d+([-+][0-9A-Za-z.-]+)?", ver):
    sys.exit("not a version: %r" % ver)
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

conf = os.path.join(root, "src-tauri", "tauri.conf.json")
raw = open(conf, encoding="utf-8", newline="").read()
eol = "\r\n" if "\r\n" in raw else "\n"
data = json.loads(raw)
data["version"] = ver
open(conf, "w", encoding="utf-8", newline="").write((json.dumps(data, indent=2) + "\n").replace("\n", eol))

toml = os.path.join(root, "src-tauri", "Cargo.toml")
raw = open(toml, encoding="utf-8", newline="").read()
new, n = re.subn(r'(?m)^(version\s*=\s*")[^"]*(")', lambda m: m.group(1) + ver + m.group(2), raw, count=1)
if n != 1:
    sys.exit("no version line in Cargo.toml")
open(toml, "w", encoding="utf-8", newline="").write(new)
print("version set to", ver)
