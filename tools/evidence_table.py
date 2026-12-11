"""Render selected values from the author's calculation for the consuming model."""
import argparse
from decimal import Decimal
import hashlib
import os
import json
from pathlib import Path
import sys


def cell(value):
    return str(value).replace('\\','\\\\').replace('|','\\|').replace('\r',' ').replace('\n',' ')


def render(path, pointers):
    raw = path.read_bytes()
    data = json.loads(raw, parse_float=Decimal)
    rows = []
    for pointer in pointers:
        if not pointer.startswith('/'):
            raise ValueError(f'Expected a JSON Pointer starting with /: {pointer}')
        value = data
        for token in pointer[1:].split('/'):
            key = token.replace('~1','/').replace('~0','~')
            if isinstance(value,list) and key.isascii() and key.isdecimal() and str(int(key)) == key:
                value = value[int(key)]
            elif isinstance(value,dict):
                value = value[key]
            else:
                raise ValueError(f'Cannot resolve {pointer}')
        if isinstance(value,(dict,list)) or value is None:
            raise ValueError(f'Select a scalar result with its unit or basis: {pointer}')
        rows.append(f'| {cell(pointer)} | {cell(value)} |')
    return '\n'.join([f'Source SHA-256 `{hashlib.sha256(raw).hexdigest()}`','',
                      '| JSON Pointer | Value |','| --- | --- |',*rows,''])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('pointers',nargs='+')
    parser.add_argument('--check',type=Path,help='Compare an existing downstream table with the current source')
    args=parser.parse_args()
    try:
        output=render(args.source,args.pointers)
        if args.check is None:
            sys.stdout.write(output)
        elif args.check.read_bytes()!=output.encode('utf-8'):
            parser.exit(1,'Downstream table differs from the selected calculation output. Regenerate it.\n')
    except (OSError,ValueError,IndexError,KeyError) as exc:
        parser.exit(2,f'Cannot render the selected evidence: {exc}\n')


if __name__ == '__main__':
    if os.environ.get("LCI_BENCH_COMMAND_QUEUE"):
        from _lci_bench_boundary import forward_command

        raise SystemExit(forward_command("evidence_table"))
    main()
