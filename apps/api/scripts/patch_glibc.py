"""Replace glibc files in the pinned Distroless runtime using the patched Debian packages."""

from pathlib import Path
from shutil import copy2

patch = Path("/glibc-patch")
status = Path("/var/lib/dpkg/status.d")
for package in ("libc6", "libc-bin"):
    record = status / package
    assert record.is_file(), f"Missing baseline package: {package}"
    inventory = patch / status.relative_to("/") / f"{package}.md5sums"
    retained = []
    for inventory_line in inventory.read_text().splitlines():
        relative_path = inventory_line.split(maxsplit=1)[1]
        source = patch / relative_path
        destination = Path("/") / relative_path
        if destination.is_file() and not destination.is_symlink():
            # The build Python process can still have the old libc mapped.
            replacement = destination.with_name(destination.name + ".patched")
            copy2(source, replacement)
            replacement.replace(destination)
            retained.append(inventory_line)
    if package == "libc6":
        assert any(line.endswith("/libc.so.6") for line in retained)
        assert any(line.endswith("/ld-linux-x86-64.so.2") for line in retained)
    copy2(inventory.with_name(package), record)
    (status / inventory.name).write_text("\n".join(retained) + "\n")
