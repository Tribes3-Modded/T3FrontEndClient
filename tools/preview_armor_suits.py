"""Select armor suits for local native tests from a retail package inventory."""

import argparse
import csv
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


CLASSES = ('Light', 'Medium', 'Heavy')
DEFAULT = 'Game default'
SUIT_ROOT = 'Topaz/Content/Topaz/Equipment/Appearance/Suits/'


def read_catalog(path):
    choices = {armor: {DEFAULT: None} for armor in CLASSES}
    with path.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            package = row['retail_package_path']
            armor = row['armor_class_from_asset_name']
            if armor not in choices or not package.startswith(SUIT_ROOT):
                continue
            group = row['package_group']
            asset = row['asset_name']
            if (not re.fullmatch(r'[A-Za-z0-9_]+', group)
                    or not re.fullmatch(r'EA_Suit_[A-Za-z0-9_]+', asset)
                    or package != f'{SUIT_ROOT}{group}/{asset}.uasset'):
                raise ValueError('Invalid suit package entry.')
            variant = re.sub(rf'(?:^|_){armor}(?:A)?(?=_|$)', '', asset.removeprefix('EA_Suit_')).strip('_')
            name = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', variant.replace('_', ' '))
            label = f'{name} ({group})'
            if label in choices[armor]:
                label = asset
            if label in choices[armor]:
                raise ValueError('Duplicate suit package entry.')
            choices[armor][label] = package
    return choices


def read_profile(path, choices):
    if not path.exists():
        return dict.fromkeys(CLASSES)
    with path.open(encoding='utf-8') as stream:
        selected = json.loads(stream.read(4096))
    if (not isinstance(selected, dict) or set(selected) != set(CLASSES)
            or any(selected[armor] not in choices[armor].values() for armor in CLASSES)):
        raise ValueError('The test profile contains an invalid or mismatched suit.')
    return selected


def save_profile(path, choices, selected):
    if set(selected) != set(CLASSES) or any(selected[armor] not in choices[armor].values() for armor in CLASSES):
        raise ValueError('Choose a suit from the list for each armor class.')
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(selected, stream, indent=2)
            stream.write('\n')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    import tkinter as tk
    from tkinter import ttk, messagebox

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', required=True, type=Path)
    parser.add_argument('--profile', required=True, type=Path)
    args = parser.parse_args()
    choices = read_catalog(args.catalog)
    selected = read_profile(args.profile, choices)
    root = tk.Tk()
    root.title('TRIBES 3 • Armor suit test picker')
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=24)
    frame.grid()
    ttk.Label(frame, text='Armor suits', font=('Segoe UI', 20, 'bold')).grid(columnspan=2, sticky='w')
    ttk.Label(frame, text='Save one suit per class for local testing.').grid(columnspan=2, sticky='w', pady=(4, 14))
    fields = {}
    for row, armor in enumerate(CLASSES, start=2):
        ttk.Label(frame, text=armor).grid(row=row, column=0, sticky='w', padx=(0, 20), pady=6)
        current = next(label for label, value in choices[armor].items() if value == selected[armor])
        field = tk.StringVar(value=current)
        fields[armor] = field
        ttk.Combobox(frame, textvariable=field, values=list(choices[armor]), state='readonly',
                     width=40).grid(row=row, column=1, sticky='w', pady=6)

    def save():
        try:
            save_profile(args.profile, choices, {armor: choices[armor][fields[armor].get()] for armor in CLASSES})
        except (OSError, ValueError) as exc:
            messagebox.showerror('Armor suits', str(exc), parent=root)
        else:
            status.set('Local test choices saved.')

    ttk.Button(frame, text='Save choices', command=save).grid(row=5, column=1, sticky='e', pady=(14, 0))
    status = tk.StringVar()
    ttk.Label(frame, textvariable=status).grid(row=6, columnspan=2, sticky='w', pady=(8, 0))
    root.mainloop()


if __name__ == '__main__':
    main()
