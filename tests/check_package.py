#!/usr/bin/env python3
"""Verify that the generated Debian package contains its runtime components."""
import argparse
import json
import stat
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
UUID = 'nexora@predator65.github.io'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('package', type=Path)
    args = parser.parse_args()
    package = args.package.resolve()
    version = subprocess.check_output(['dpkg-deb', '--field', str(package), 'Version'], text=True).strip()
    if f"VERSION = '{version}'" not in (ROOT / 'nexora.py').read_text():
        raise SystemExit('Package version differs from application version')
    with tempfile.TemporaryDirectory(prefix='nexora-package-') as directory:
        root = Path(directory)
        subprocess.run(['dpkg-deb', '--extract', str(package), directory], check=True)
        paths = ['usr/bin/nexora', 'usr/share/nexora/nexora.py', 'usr/share/nexora/nexora_settings.py',
                 'usr/share/applications/nexora.desktop', 'usr/share/icons/hicolor/128x128/apps/nexora.png',
                 'usr/share/doc/nexora/README.md', 'usr/share/doc/nexora/copyright']
        extension = root / 'usr/share/gnome-shell/extensions' / UUID
        paths += [str((extension / name).relative_to(root)) for name in ('metadata.json', 'extension.js', 'stylesheet.css')]
        for relative in paths:
            path = root / relative
            if not path.is_file() or not path.stat().st_size:
                raise SystemExit(f'Missing or empty package file: {relative}')
        if not (root / 'usr/bin/nexora').stat().st_mode & stat.S_IXUSR:
            raise SystemExit('Package launcher is not executable')
        if json.loads((extension / 'metadata.json').read_text())['uuid'] != UUID:
            raise SystemExit('Incorrect extension UUID')
        for name in ('nexora.py', 'nexora_settings.py'):
            source = root / 'usr/share/nexora' / name
            if source.read_bytes() != (ROOT / name).read_bytes():
                raise SystemExit(f'Outdated application file in package: {name}')
            compile(source.read_text(), str(source), 'exec')
        for name in ('extension.js', 'stylesheet.css', 'metadata.json'):
            if (extension / name).read_bytes() != (ROOT / 'extensions' / UUID / name).read_bytes():
                raise SystemExit(f'Outdated extension file in package: {name}')
        subprocess.run(['node', '--check', str(extension / 'extension.js')], check=True)
        subprocess.run(['desktop-file-validate', str(root / 'usr/share/applications/nexora.desktop')], check=True)
    print(f'Package validated: {package.name}')


if __name__ == '__main__':
    main()
