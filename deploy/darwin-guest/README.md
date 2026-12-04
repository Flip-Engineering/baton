# Darwin package installation on the Linux homelab

The `darwin-arm64-install` job selects the existing Linux cross-build capability. GitHub checks out the producer commit and downloads its artifact on Linux. The Actions custom shell runs that step's original Bash file in a fresh ARM64 macOS guest. The guest receives the archived Git commit, the producer manifest, `SHA256SUMS`, and the release archive. The GitHub token, runner environment, and host filesystem stay on Linux.

## Host and guest preparation

The two eligible runners on `atari-homelab` use the same software-emulated VM image. Prepare a clean, shut-down macOS template from an approved, pinned source. Keep it outside runner workspaces. Populate `~/baton-ci-tools/bin` in the template with Python 3.11 or later, Node.js 22 or later, and Git. The `admin` user accepts a dedicated SSH public key. Pin the guest's Ed25519 host key under the name `baton-darwin-guest`. Leave `~/baton-run` available for the job to create. Preparation and future template updates take place before candidate code runs.

For a Tart template pull on the homelab, use `prepare-template.py` with an explicit work directory on `/tank`. Supply the pinned OCI manifest and the approved Python fetch and assembly helpers. The fetch helper uses its working directory for `oci-manifest.json` and `layers/`. The assembly helper receives that directory as its argument and writes the verified disk, auxiliary image, configuration and `assembled` marker to `guest/`.

```sh
python3 deploy/darwin-guest/prepare-template.py \\
  --work-volume /tank/path/to/your/darwin-prep \\
  --manifest /path/to/oci-manifest.json \\
  --manifest-sha256 'sha256:<pinned-digest>' \\
  --fetch /path/to/approved/fetch.py \\
  --assemble /path/to/approved/assemble.py
```

The command prints a private run directory containing the exact manifest, helper logs and preparation receipt. On the Linux host it reaps each helper and its descendants before removing the layer cache and incomplete assembly. This cleanup runs on success, failure, or a HUP, INT or TERM signal. A verified `guest/` remains in the run directory on success. Store the later boot and package qualification receipts alongside it before publishing the sealed template. The per-job dispatcher consumes that sealed template.

Install the following files together in `/opt/baton2-darwin-guest` on the Linux host. Root owns the directory and its files. Grant the two eligible runner service users read access, directory traversal and execute access for `dispatch` and QEMU. Grant the same users read access to the guest-only SSH identity. Share this one directory and inode for `image-id` across their service mount namespaces. Their private `/tmp` must have room for the job writes. The Linux host supplies `qemu-img`, util-linux `flock` and `setpriv`, OpenSSH, Unix-socket-capable `nc`, Git, Python, tar, and gzip.

| File | Content |
| --- | --- |
| `dispatch`, `read-receipts.py` | Reviewed copies of these two repository files |
| `qemu-system-aarch64`, `firmware.bin` | Pinned vmapple-capable QEMU and its boot firmware |
| `disk.img`, `aux.img`, `ecid` | Read-only raw system and auxiliary images and their matching decimal ECID |
| `identity`, `known_hosts` | Private key confined to the guest and its pinned host-key entry |
| `image-id` | Output of `sha256sum firmware.bin qemu-system-aarch64 aux.img disk.img` from the sealed template directory |

The qualification used Cirrus Labs' `macos-golden-gate-vanilla:27.2` image, OCI manifest `sha256:b35695ce30453bcc1db961a476740be72a44c2a2e464b73ece1ff0fcac12a873`, and an x86 Linux host. QEMU's vmapple boot firmware is emulated. The job records Darwin's own architecture, OS build, SIP, authenticated-root and boot-argument checks. Apple hardware secure boot has a separate trust chain.

## Job results

One job at a time holds the host image lock. Each guest gets two private writable overlays, four emulated CPUs, 8 GiB of memory, and a private Unix socket for SSH. QEMU user networking restricts outbound traffic. The host allows up to 90 minutes for cold boot and authenticated SSH. The guest executes the package check with the selected source SHA, actual run ID and attempt.

The retained artifact contains the step's exit code, guest identity, system and tool versions, checksums, stdout, stderr, and the original smoke and install JSON receipts. `guest-evidence.tar.gz` holds the rest of the guest's diagnostic files, including command streams. The producer archive supplies the extracted application files. A nonzero guest exit fails the check. A successful exit also requires a `passed` smoke receipt and a `ready` installation receipt. The host records overlay removal in `cleanup-exit-code` and any error output in `cleanup.stderr`. A removal error fails an otherwise successful job. An earlier nonzero step or transport result keeps its exit code.
