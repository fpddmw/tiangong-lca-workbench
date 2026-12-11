"""Extract a reusable, page-numbered text layer from a local source PDF."""
import argparse
import hashlib
import os
from pathlib import Path

from pypdf import PdfReader


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path)
    parser.add_argument('--first', type=int, default=1, help='First physical page, starting at 1')
    parser.add_argument('--last', type=int, help='Last physical page, inclusive')
    args = parser.parse_args()
    with args.pdf.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        stream.seek(0)
        reader = PdfReader(stream)
        end = len(reader.pages) if args.last is None else args.last
        if not 1 <= args.first <= end <= len(reader.pages):
            parser.error(f'Page range must be within 1–{len(reader.pages)}')
        print(f'{args.pdf.name} | SHA-256 {digest} | {len(reader.pages)} pages')
        for page in range(args.first, end + 1):
            print(f'\n[Page {page}]')
            text = reader.pages[page - 1].extract_text(extraction_mode='layout')
            if text and text.strip():
                safe = text.encode('utf-8', 'replace').decode('utf-8')
                print(safe)
            else:
                print('[No text layer. Check the original page image.]')


if __name__ == '__main__':
    if os.environ.get("LCI_BENCH_COMMAND_QUEUE"):
        from _lci_bench_boundary import forward_command

        raise SystemExit(forward_command("evidence_pages"))
    main()
