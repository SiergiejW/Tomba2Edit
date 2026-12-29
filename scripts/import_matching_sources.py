"""Bundle a pinned 2Tombi2Decomp GitHub tarball for offline code viewing.

Usage: python scripts/import_matching_sources.py archive.tar.gz --commit SHA
Only source, headers, US symbol maps and attribution are retained, never game data.
"""

import argparse
import json
from pathlib import Path
import re
import tarfile
import zipfile


def bundle(archive, commit, destination):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('A full commit SHA is required.')
    count = 0
    with (
        tarfile.open(archive) as source,
        zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as output,
    ):
        for member in source:
            path = member.name.partition('/')[2]
            if not member.isfile() or not (
                path.startswith('src/')
                and path.endswith('.c')
                or path.startswith('include/')
                and path.endswith('.h')
                or re.fullmatch(r'config/symbol_addrs_\w+\.txt', path)
                or path in ('README.md', 'THIRD_PARTY_NOTICES.md', 'LICENSE')
            ):
                continue
            output.writestr(path, source.extractfile(member).read())
            count += 1
        output.writestr(
            'provenance.json',
            json.dumps(
                {
                    'repository': 'https://github.com/afsenovilla/2Tombi2Decomp',
                    'commit': commit,
                    'build': 'us-retail',
                },
                indent=2,
            ),
        )
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive')
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / 'decomp/2Tombi2Decomp.zip'
    print(f'{bundle(args.archive, args.commit, target)} files -> {target}')
