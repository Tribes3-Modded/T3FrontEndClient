"""Create a clean Phoenix lobby workspace from the Git overlay and local Unreal sources."""
from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from run_preview import OVERLAY, REQUIRED_CONTENT


PROJECT = 'TribesRecovered.uproject'
RETAIL_EXE = 'Topaz/Binaries/Win64/TribesRivals.exe'
RETAIL_PAKS = 'Topaz/Content/Paks'
LOCAL_SOURCE_DIRS = ('Config', 'Source', 'Build', 'Plugins')
GENERATED = ('Binaries', 'Intermediate', 'DerivedDataCache', 'Saved', '.vs', '.git')


def provision(retail, seed, content, output):
    """Stage local authoring inputs and apply the reviewed menu files to an empty workspace."""
    retail, seed, content, output = (Path(p).resolve() for p in (retail, seed, content, output))
    if not (retail / RETAIL_EXE).is_file() or not (retail / RETAIL_PAKS).is_dir():
        raise ValueError('Use the root of your local TRIBES 3: Rivals installation.')
    if not (seed / PROJECT).is_file() or any(not (seed / name).is_dir() for name in ('Source', 'Config')):
        raise ValueError('Supply the local UE 5.8 TribesRecovered source scaffold, including Source and Config.')
    if not content.is_dir():
        raise ValueError('Supply the locally authored, uncooked Unreal Content directory.')
    missing = [name for name in REQUIRED_CONTENT if name.startswith('Content/')
               and not (content / name.removeprefix('Content/')).is_file()]
    if missing:
        raise ValueError('The uncooked Content input is missing: ' + ', '.join(missing))
    for root in (retail, seed, content, OVERLAY):
        if output == root or root in output.parents or output in root.parents:
            raise ValueError('Choose a new preview folder outside the input trees.')
    if output.exists():
        raise FileExistsError(f'Preview output already exists: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='phoenix-preview-', dir=output.parent) as temp:
        staged = Path(temp) / 'project'
        staged.mkdir()
        shutil.copy2(seed / PROJECT, staged / PROJECT)
        for name in LOCAL_SOURCE_DIRS:
            if (seed / name).is_dir():
                shutil.copytree(seed / name, staged / name, ignore=shutil.ignore_patterns(*GENERATED))
        shutil.copytree(content, staged / 'Content', ignore=shutil.ignore_patterns(*GENERATED))
        for name in ('Source', 'Content'):
            shutil.copytree(OVERLAY / name, staged / name, dirs_exist_ok=True)
        (staged / 'PhoenixInputs.json').write_text(json.dumps({
            'retail': str(retail), 'scaffold': str(seed), 'uncooked_content': str(content),
        }, indent=2) + '\n', encoding='utf-8')
        staged.rename(output)
    return output / PROJECT


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--retail', required=True, type=Path, help='Local retail installation root.')
    parser.add_argument('--seed', required=True, type=Path, help='Local UE 5.8 TribesRecovered source scaffold.')
    parser.add_argument('--content', required=True, type=Path, help='Local uncooked Content directory.')
    parser.add_argument('--output', required=True, type=Path, help='New folder outside the input project.')
    args = parser.parse_args()
    try:
        print(provision(args.retail, args.seed, args.content, args.output))
    except (OSError, ValueError) as exc:
        parser.exit(2, f'{exc}\n')


if __name__ == '__main__':
    main()
