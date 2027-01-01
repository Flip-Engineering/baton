"""The installed Baton layout, staged from the programs that check-native.sh builds.

The package's own code writes the helper files, so a suite runs what an installation
holds. The complete CLI stands in for the recovery program: both run the same recovery.
"""
import importlib.util
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILT = ROOT / '.scratch/bend2'
PROGRAMS = {'baton-focused': 'receive-focused', 'baton-full': 'baton2',
            'baton2': 'baton2', 'baton-recovery': 'baton2'}


def stage(directory, focused=None, full=None):
    """Write bin, libexec and share below DIRECTORY and return it."""
    directory = pathlib.Path(directory)
    spec = importlib.util.spec_from_file_location('package_native', ROOT / 'bend2/scripts/package-native.py')
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)
    package.stage_adapters(directory)
    (directory / 'bin').mkdir()
    given = {'receive-focused': focused, 'baton2': full}
    for name, program in PROGRAMS.items():
        # A program finds its siblings and helpers from its real path, so these are copies.
        shutil.copy2(given[program] or BUILT / program, directory / 'bin' / name)
    return directory
