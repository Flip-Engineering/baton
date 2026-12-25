#!/usr/bin/env python3
"""Prepare a pinned Tart template on an explicit non-root work volume."""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


STOP_SIGNALS = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)


def adopt_helper_descendants():
    # Linux reparents orphaned helper descendants to this process so they can
    # be reaped before the scratch directory is removed.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def stop_helper(process):
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()

    # This process launches one helper at a time. Any remaining children have
    # been adopted from that helper, including children that left its session.
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            for child in Path("/proc/thread-self/children").read_text().split():
                try:
                    os.kill(int(child), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.01)


def run_helper(script, args, scratch, log_path, check_cancel):
    check_cancel()
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-E", str(script), *args],
            cwd=scratch,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            while process.returncode is None:
                check_cancel()
                try:
                    process.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            stop_helper(process)
        check_cancel()
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, process.args)


def verify_assembled_guest(guest):
    if guest.is_symlink():
        raise ValueError("assembler returned a guest directory symlink")
    disks = [guest / name for name in ("disk.img", "disk.asif") if (guest / name).is_file()]
    if len(disks) != 1:
        raise ValueError("assembler must produce one disk image")
    disk = disks[0]
    marker = guest / "assembled"
    auxiliary = guest / "aux.img.trimmed"
    configuration = guest / "vm.toml"
    for path in (disk, marker, auxiliary, configuration):
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"missing or invalid assembled guest file {path.name}")
    if marker.read_text().strip() != str(disk.stat().st_size):
        raise ValueError("assembled marker does not match the disk size")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-volume", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True, help="pinned OCI manifest digest")
    parser.add_argument("--fetch", required=True, type=Path, help="approved Python fetch helper")
    parser.add_argument("--assemble", required=True, type=Path, help="approved Python assembly helper")
    args = parser.parse_args()

    try:
        volume = args.work_volume.resolve(strict=True)
        if not volume.is_dir() or volume.stat().st_dev == Path("/").stat().st_dev:
            parser.error("--work-volume must be a directory on a non-root filesystem")
        manifest = args.manifest.read_bytes()
        fetch = args.fetch.resolve(strict=True)
        assemble = args.assemble.resolve(strict=True)
    except OSError as error:
        parser.error(str(error))

    digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
    if digest != args.manifest_sha256:
        parser.error("OCI manifest does not match its pinned digest")

    pending = None

    def cancel(signum, _frame):
        nonlocal pending
        if pending is None:
            pending = signum

    def check_cancel():
        if pending is not None:
            raise SystemExit(128 + pending)

    adopt_helper_descendants()
    for sig in STOP_SIGNALS:
        signal.signal(sig, cancel)
    run = Path(tempfile.mkdtemp(prefix="darwin-template-", dir=volume))
    print(run, flush=True)
    phase = "manifest"
    result = 1
    try:
        (run / "oci-manifest.json").write_bytes(manifest)
        with tempfile.TemporaryDirectory(prefix=".prepare-", dir=run) as temporary:
            scratch = Path(temporary)
            (scratch / "oci-manifest.json").write_bytes(manifest)
            (scratch / "layers").mkdir()
            phase = "fetch"
            run_helper(fetch, [], scratch, run / "fetch.log", check_cancel)
            phase = "assemble"
            run_helper(assemble, [str(scratch)], scratch, run / "assemble.log", check_cancel)
            phase = "verify"
            verify_assembled_guest(scratch / "guest")
            check_cancel()
            (scratch / "guest").rename(run / "guest")
            phase = "cleanup"
        check_cancel()
        phase = "complete"
        result = 0
    except subprocess.CalledProcessError as error:
        result = error.returncode if error.returncode > 0 else 128 - error.returncode
        print(f"{phase} helper exited with status {result}. See {run}.", file=sys.stderr)
    except (OSError, ValueError) as error:
        print(f"{phase} failed. {error}", file=sys.stderr)
    except SystemExit as error:
        result = error.code
    finally:
        (run / "preparation.json").write_text(json.dumps({
            "manifest": digest,
            "phase": phase,
            "exit_code": result,
        }, indent=2) + "\n")
    return result


if __name__ == "__main__":
    sys.exit(main())
