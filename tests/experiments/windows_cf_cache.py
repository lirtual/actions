"""Branch-only benchmark of the reviewed cf CLI installation."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

prefix = Path.home() / ".session-actions" / "npm"
mode = sys.argv[1]
if mode == "verify":
    package = json.loads((prefix / "node_modules/cf/package.json").read_text(encoding="utf-8"))
    assert package["version"] == "1.0.0-rc.1"
    subprocess.run(["cmd.exe", "/d", "/c", str(prefix / "cf.cmd"), "--version"], check=True)
elif mode in ("manifest", "check"):
    digest = hashlib.sha256()
    for path in sorted(prefix.rglob("*")):
        if path.is_symlink():
            raise ValueError("unexpected symlink in installed prefix")
        if path.is_file():
            digest.update(path.relative_to(prefix).as_posix().encode())
            digest.update(b"\\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    result = digest.hexdigest()
    if mode == "check":
        if result != os.environ["EXPECTED_MANIFEST"]:
            raise ValueError("manifest mismatch")
        print("Installed prefix content matches seed")
    else:
        node = subprocess.check_output(["node.exe", "--version"], text=True).strip()
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"manifest={result}\nnode={node}\n")
        print("Node:", node)
else:
    raise ValueError("invalid mode")
