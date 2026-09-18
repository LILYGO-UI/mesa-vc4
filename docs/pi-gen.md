# Consuming the runtime in pi-gen

The product image repository selects package versions and activates services.
This runtime repository builds the DEB and its release metadata. It does not
modify pi-gen, provide a configured remote release repository or publish an
APT repository.

Use an ARM64 base whose packages satisfy the generated DEB's dependencies.
The initial profile targets a Debian Trixie-compatible userspace. The image
must also supply a working VC4 DRM kernel driver and product display setup.
The DEB supplies only userspace libraries.

## Lock and collect packages

Build or package the runtime following [build.md](build.md). Select the
resulting `lilygo-ui-mesa-vc4_26.2.0-2_arm64.release.json` and commit it to the
image repository. It records the exact DEB filename, package/version,
architecture, size, SHA-256 and source provenance. Keep the matching DEB in
an artifact directory or download it from a release location controlled by
your project.

There is no assumed GitHub repository or release URL. For a local build:

```sh
mkdir -p stage-lilygo-ui/00-packages/files
cp /path/to/packages/lilygo-ui-mesa-vc4_26.2.0-2_arm64.deb \
  stage-lilygo-ui/00-packages/files/
cp /path/to/packages/lilygo-ui-mesa-vc4_26.2.0-2_arm64.release.json \
  stage-lilygo-ui/00-packages/files/
```

If artifacts are hosted later, download the DEB from that release location
and verify it against the lock already selected in the image repository.
Do not use a floating `latest` URL or replace the trusted lock with metadata
downloaded alongside an unreviewed package. The lock pins this DEB; pinning
the distribution's APT dependencies and image inputs is a separate image
reproducibility concern.

## Add a custom image stage

Use a custom stage after the Lite base (`stage2`) and before image export.
For example, configure the image's `STAGE_LIST` to include:

```sh
STAGE_LIST="stage0 stage1 stage2 stage-lilygo-ui"
```

Keep CM0 hardware configuration and other product stages in the product's
stage list. The example below is a stage template to copy into the image
repository; this repository does not install it automatically.

Create executable `stage-lilygo-ui/prerun.sh` so the stage inherits the base
root filesystem:

```bash
#!/bin/bash -e
if [ ! -d "${ROOTFS_DIR}" ]; then
    copy_previous
fi
```

Create `stage-lilygo-ui/EXPORT_IMAGE` with the product image suffix, adapting
any additional export options required by the selected pi-gen revision:

```sh
IMG_SUFFIX="-lilygo-ui"
```

If stage2 already has `EXPORT_IMAGE`, creating `stage2/SKIP_IMAGES` avoids
exporting an extra base image. It still runs stage2 to produce the base used
by the custom stage.

Create executable `stage-lilygo-ui/00-packages/00-run.sh`:

```bash
#!/bin/bash -e

package_files="${SUB_STAGE_DIR}/files"
package_name="lilygo-ui-mesa-vc4_26.2.0-2_arm64"

# Validate the lock and artifact on the pi-gen host before copying to rootfs.
python3 - "${package_files}" "${package_name}" <<'PY'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

directory, stem = Path(sys.argv[1]), sys.argv[2]
lock = json.loads((directory / f"{stem}.release.json").read_text())
expected = {
    "schema_version": 1,
    "package": "lilygo-ui-mesa-vc4",
    "version": "26.2.0-2",
    "architecture": "arm64",
    "file": f"{stem}.deb",
}
for key, value in expected.items():
    if lock.get(key) != value:
        raise SystemExit(f"Unexpected package lock field: {key}")
deb = directory / lock["file"]
if deb.stat().st_size != lock["size"]:
    raise SystemExit("DEB size mismatch")
with deb.open("rb") as stream:
    checksum = hashlib.file_digest(stream, "sha256").hexdigest()
if checksum != lock["sha256"]:
    raise SystemExit("DEB SHA-256 mismatch")
for field, key in [("Package", "package"), ("Version", "version"),
                   ("Architecture", "architecture")]:
    actual = subprocess.check_output(
        ["dpkg-deb", "-f", str(deb), field], text=True).strip()
    if actual != lock[key]:
        raise SystemExit(f"DEB control field mismatch: {field}")
PY

# pi-gen may bind-mount /tmp into chroot. Use /var/tmp for package input.
install -d "${ROOTFS_DIR}/var/tmp/lilygo-debs"
install -m 0644 "${package_files}/${package_name}.deb" \
  "${ROOTFS_DIR}/var/tmp/lilygo-debs/"

on_chroot <<'CHROOT'
apt-get update
apt-get install -y /var/tmp/lilygo-debs/lilygo-ui-mesa-vc4_26.2.0-2_arm64.deb
rm /var/tmp/lilygo-debs/lilygo-ui-mesa-vc4_26.2.0-2_arm64.deb
rmdir /var/tmp/lilygo-debs
CHROOT
```

Enable the stage scripts before running pi-gen:

```sh
chmod +x stage-lilygo-ui/prerun.sh stage-lilygo-ui/00-packages/00-run.sh
```

The host-side example requires Python 3.11+ and `dpkg-deb`. pi-gen's normal
ARM64 chroot support and configured APT repositories resolve the DEB's
runtime dependencies. Apply the same lock/check/install process to Launcher,
fonts and each application package. Select their runtime packages explicitly
in the image repository.

## Select the private runtime

Installation does not activate the private libraries. After the product
stage has installed Launcher, copy
[`50-vc4-runtime.conf`](../examples/systemd/50-vc4-runtime.conf) into the image
stage's `files/` directory and add:

```bash
install -d "${ROOTFS_DIR}/etc/systemd/system/lilygo-ui-launcher.service.d"
install -m 0644 "${SUB_STAGE_DIR}/files/50-vc4-runtime.conf" \
  "${ROOTFS_DIR}/etc/systemd/system/lilygo-ui-launcher.service.d/50-vc4-runtime.conf"

on_chroot <<'CHROOT'
systemctl enable lilygo-ui-launcher.service
CHROOT
```

The service starts on image boot. Do not start DRM applications while building
the chroot. Keep the drop-in in the product image configuration; the runtime
DEB intentionally does not install it.

Export the image together with its selected release locks and an installed
package version list, for example the output of
`dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n'` inside the
completed root filesystem. Boot the candidate image on the target and carry
out the [activation and graphics checks](build.md#activation-and-target-validation),
including verifying the loaded library paths and repeated application
switches. Record the image identity and exact runtime DEB SHA-256 with those
results before promoting that image.
