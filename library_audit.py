"""Offline MAME ROM verifier. Running this file audits; importing it never runs MAME."""
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path, PureWindowsPath

EXE = 'Emulators/MAME 0.254/mame.exe'
XML = 'Data/Platforms/Arcade.xml'
REL = PureWindowsPath('../mame-merged/mame-merged')
NAME = r'[a-z0-9_]{1,32}'
VERDICT = re.compile(rf'romset ({NAME})(?: \[({NAME})\])? is (good|best available|bad)')
FILE = 'library-audit-v1.json'


def locations(data_dir, library):
    library = Path(library).resolve()
    roms = (library.parent / 'mame-merged/mame-merged').resolve()
    dest = Path(data_dir).resolve()
    if any(dest.is_relative_to(p) or p.is_relative_to(dest) for p in (library, roms)):
        raise ValueError('Audit data must be separate from the cabinet installation')
    exe = (library / EXE).resolve()
    xml = (library / XML).resolve()
    if not exe.is_relative_to(library) or not xml.is_relative_to(library):
        raise ValueError('Source path outside installation')
    return dest, exe, xml, roms


def snapshot(exe, xml, roms):
    """Fingerprint metadata of every ROM/BIOS/CHD, not just directory mtime."""
    digest = hashlib.sha256()
    archives = set()
    def add(name, st):
        digest.update(json.dumps([name, st.st_mode, st.st_size, st.st_mtime_ns]).encode() + b'\n')
    for p in (exe, xml, roms):
        add(str(p), p.stat())
    def visit(folder, prefix):
        with os.scandir(folder) as entries:
            for e in sorted(entries, key=lambda item: item.name):
                name = prefix + e.name
                # On Windows, DirEntry.stat can reuse stale enumeration metadata
                # (notably after a file is created inside a nested ROM directory).
                # Stat the path directly so both snapshots use current metadata.
                st = os.stat(e.path, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 1024:
                    raise ValueError('Linked ROM entries cannot be fingerprinted safely')
                add(name, st)
                if stat.S_ISDIR(st.st_mode): visit(e.path, name + '/')
                elif not prefix and stat.S_ISREG(st.st_mode) and e.name.endswith('.zip'):
                    archives.add(e.name[:-4])
    visit(roms, '')
    return digest.hexdigest(), archives


def candidates(xml):
    names = set()
    for _, game in ET.iterparse(xml, events=('end',)):
        if game.tag == 'Game':
            p = PureWindowsPath(game.findtext('ApplicationPath', ''))
            if p.parent == REL and p.suffix.lower() == '.zip' and re.fullmatch(NAME, p.stem):
                names.add(p.stem)
            game.clear()
    return sorted(names)


def classify(names, output, code, archives):
    names = set(names)
    results = {}
    summary = False
    for line in output.splitlines():
        m = VERDICT.fullmatch(line)
        if m and m[1] in names:
            rom, parent, verdict = m.groups()
            if rom in results: raise ValueError('Repeated audit verdict')
            archive = next((a for a in (rom, parent) if a in archives), None)
            if verdict != 'bad' and not archive: verdict = 'no archive'
            results[rom] = [verdict, archive if verdict in ('good','best available') else None]
        if re.fullmatch(r'\d+ romsets? found, \d+ (?:was|were) OK\.', line): summary = True
        unknown = re.fullmatch(r"No matching systems found for '([a-z0-9_]+)'",line)
        if unknown and unknown[1] in names: results[unknown[1]] = ['unknown system', None]
    if code not in (0,2,5) or (not summary and not results):
        raise RuntimeError(f'Unexpected MAME result ({code}): {output[-1000:]}')
    for name in names - results.keys():
        results[name] = ['missing' if summary else 'unresolved', None]
    return results


def audit(data_dir, library, batch_size=64):
    if not 1 <= batch_size <= 256: raise ValueError('Invalid batch size')
    dest, exe, xml, roms = locations(data_dir, library)
    stamp, archives = snapshot(exe, xml, roms)
    names = candidates(xml)
    if not names: raise ValueError('No ROM candidates in catalog')
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest, prefix='audit-') as work:
        rows = {}
        for i in range(0, len(names), batch_size):
            batch = names[i:i+batch_size]
            def check(batch):
                p = subprocess.run([str(exe), '-noreadconfig','-nowriteconfig','-noplugins','-output','none','-rompath',str(roms),'-verifyroms', *batch], cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', timeout=600)
                return classify(batch, p.stdout, p.returncode, archives)
            result = check(batch)
            # MAME may omit its final summary on an unknown system; resolve silences separately.
            for rom, (status, _) in list(result.items()):
                if status == 'unresolved': result.update(check([rom]))
            rows.update(result)
            print(f'Audited {len(rows)}/{len(names)}', flush=True)
        if snapshot(exe, xml, roms)[0] != stamp: raise RuntimeError('Sources changed during verification')
        report = dict(version=1, completed_ns=time.time_ns(), stamp=stamp, results=rows)
        tmp = Path(work) / FILE
        tmp.write_text(json.dumps(report, indent=1), encoding='utf-8')
        tmp.replace(dest / FILE)
        return dict(Counter(v[0] for v in rows.values()))


def verified_profiles(data_dir, library):
    """Read-only: return additional verified profiles, or {} for curated-only fallback."""
    try:
        dest, exe, xml, roms = locations(data_dir, library)
        report_path = dest / FILE
        if report_path.resolve().parent != dest or report_path.stat().st_size > 8_000_000: return {}
        report = json.loads(report_path.read_text(encoding='utf-8'))
        stamp, archives = snapshot(exe, xml, roms)
        if report['version'] != 1 or report['stamp'] != stamp: return {}
        result = {}
        for rom, (status, archive) in report['results'].items():
            if status in ('good', 'best available'):
                if not re.fullmatch(NAME, rom) or archive not in archives or not re.fullmatch(NAME,archive): return {}
                result[rom] = archive
        return result
    except (ValueError, OSError, KeyError, AttributeError, TypeError, RecursionError):
        return {}


if __name__ == '__main__':
    print(json.dumps(audit(Path(os.environ['LOCALAPPDATA'])/'AfterHoursArcade', Path.home()/'LaunchBox'), sort_keys=True))
