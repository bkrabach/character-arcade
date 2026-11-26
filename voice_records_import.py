"""Inventory or explicitly import retained GPT Live caption deltas from cabinet diagnostics.

Diagnostics were best-effort and sanitized before storage. An import is always a
partial historical projection, not a complete or verbatim transcript of the call.
The default CLI path reads the legacy detail directory and prints only counts.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys

import diagnostics


SOURCE = 'legacy_diagnostics'
SPEAKERS = {
    'session.input_transcript.delta': 'user',
    'session.output_transcript.delta': 'assistant',
}
MARKERS = ('[redacted]', '[truncated]', '[unparsed]', '[omitted]',
           '[transport omitted]', '[opaque data omitted]')


def _integer(n, minimum=0):
    return type(n) is int and minimum <= n <= (1 << 53) - 1


def _timestamp(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except (ValueError, OverflowError):
        return False


def scan(source_root):
    """Return counts and per-call batches for trusted local import; never print text.

    Only top-level session input/output transcript deltas are speech captions in
    this client. Nested response.output_text/done records are not extra speech.
    Timestamp is journal receipt time, not exact spoken time; elapsed_ms is the
    original client trace's elapsed time. Client sequence is shared with other
    trace events, so gaps must be computed before filtering to caption deltas.
    """
    directory = Path(source_root) / 'details'
    present = diagnostics._directory(directory)
    stats = Counter(segments=0, trace_events=0, invalid_trace_events=0,
                    duplicate_trace_events=0, conflicting_trace_sequences=0,
                    calls_with_traces=0, calls_with_captions=0, calls_with_trace_gaps=0,
                    user_deltas=0, assistant_deltas=0, deltas_with_limits=0,
                    unreadable_caption_deltas=0, counted_omitted_chars=0)
    traces = defaultdict(dict)
    conflicts = defaultdict(set)
    if present:
        for path in sorted(directory.iterdir()):
            match = diagnostics.NAME.fullmatch(path.name)
            if not match:
                continue
            seen = False
            for row in diagnostics.rows(path):
                seen = True
                if row['event'] != 'voice.client':
                    continue
                stats['trace_events'] += 1
                call_id, payload = row.get('call_id'), row.get('payload')
                if (not isinstance(call_id, str) or not diagnostics.LABEL.fullmatch(call_id)
                        or row.get('session') != match[2] or not _integer(row.get('seq'), 1)
                        or not _timestamp(row.get('ts')) or not isinstance(payload, dict)
                        or not _integer(payload.get('seq'), 1)):
                    stats['invalid_trace_events'] += 1
                    continue
                key = (match[2], call_id)
                seq = payload['seq']
                old = traces[key].get(seq)
                if old is not None:
                    if old[0]['payload'] == payload:
                        stats['duplicate_trace_events'] += 1
                    elif seq not in conflicts[key]:
                        conflicts[key].add(seq)
                        stats['conflicting_trace_sequences'] += 1
                    continue
                traces[key][seq] = row, path.name
            stats['segments'] += seen
    stats['calls_with_traces'] = len(traces)
    batches = []
    for (session_id, call_id), events in sorted(traces.items()):
        ordered = sorted(events)
        gaps = 0
        previous = 0
        loss_reported = False
        has_end = False
        character = None
        deltas = []
        for seq in ordered:
            gaps += seq - previous - 1
            previous = seq
            if seq in conflicts.get((session_id, call_id), ()):
                continue
            row, segment = events[seq]
            payload = row['payload']
            kind = payload.get('kind')
            loss_reported |= bool(payload.get('lost_before') or row.get('dropped_before'))
            has_end |= kind == 'end'
            if kind == 'mic.request' and payload.get('character') in ('bit', 'raster'):
                character = payload['character']
            event_type = payload.get('event_type')
            if (kind != 'receive' or not isinstance(event_type, str)
                    or event_type not in SPEAKERS or event_type != payload.get('type')):
                continue
            text = payload.get('text')
            elapsed_ms = payload.get('elapsed_ms')
            if not isinstance(text, str) or not _integer(elapsed_ms):
                stats['unreadable_caption_deltas'] += 1
                continue
            limits = []
            if row.get('limits'):
                limits.append('journal_sanitized')
            omitted = payload.get('omitted_chars')
            if not _integer(omitted):
                omitted = None
                limits.append('omission_count_unknown')
            elif omitted:
                stats['counted_omitted_chars'] += omitted
                limits.append('client_truncated')
            if any(marker in text for marker in MARKERS):
                limits.append('sanitizer_marker')
            if text.lstrip().startswith(('[', '{')) and not any(marker in text for marker in MARKERS):
                # Journal may parse and re-serialize JSON-looking caption chunks.
                limits.append('possibly_normalized')
            if diagnostics.SENSITIVE_TEXT.search(text):
                text = '[redacted]'
                limits.append('import_sanitized')
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
                text = ''.join('\ufffd' if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text)
                limits.append('invalid_unicode_replaced')
            role = SPEAKERS[event_type]
            stats[role + '_deltas'] += 1
            stats['deltas_with_limits'] += bool(limits)
            deltas.append(dict(role=role, text=text, source_seq=seq, source_ts=row['ts'],
                               source_elapsed_ms=elapsed_ms, journal_seq=row['seq'],
                               source_segment=segment, event_type=event_type,
                               omitted_chars=omitted, limits=limits))
        stats['calls_with_trace_gaps'] += bool(gaps or loss_reported or conflicts.get((session_id, call_id)))
        if deltas:
            batches.append(dict(source=SOURCE, coverage='partial', cabinet_session_id=session_id,
                                source_call_id=call_id, character=character, trace_seq_gaps=gaps,
                                conflicting_trace_sequences=len(conflicts.get((session_id, call_id), ())),
                                source_loss_reported=loss_reported, source_end_seen=has_end,
                                deltas=deltas))
    stats['calls_with_captions'] = len(batches)
    return dict(stats, source=SOURCE, coverage='partial', details_directory_present=present), batches


def inventory(source_root):
    """Return counts only, without exposing transcript chunks to callers."""
    summary, _ = scan(source_root)
    return summary


def import_retained(source_root, store):
    """Import explicitly. Store must provide idempotent import_legacy_call(batch).

    The store must keep separate historical identities (cabinet_session_id,
    source_call_id, source_seq) and the partial-coverage label. It returns the
    number of newly inserted deltas for each call; existing identities are not
    overwritten. This is intentionally not an alias for the live append path.
    """
    summary, batches = scan(source_root)
    summary['inserted_deltas'] = sum(store.import_legacy_call(batch) for batch in batches)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=diagnostics.data_root(),
                        help='legacy cabinet root (reads only its details directory)')
    parser.add_argument('--apply', action='store_true', help='write to the explicitly selected local VoiceRecords store')
    parser.add_argument('--destination-root', type=Path, help='local VoiceRecords data root; required with --apply')
    args = parser.parse_args(argv)
    if args.apply != (args.destination_root is not None):
        parser.error('--apply and --destination-root must be used together')
    try:
        if args.apply:
            from voice_records import VoiceRecords
            if not hasattr(VoiceRecords, 'import_legacy_call'):
                raise ImportError('legacy import not supported')
            result = import_retained(args.source_root, VoiceRecords(args.destination_root))
        else:
            result = inventory(args.source_root)
    except (OSError, ImportError, ValueError):
        # Exceptions should never print private caption text or private paths.
        print('Voice records import could not complete; check source availability and store support.', file=sys.stderr)
        return 1
    print(json.dumps(dict(result, mode='import' if args.apply else 'dry-run'), sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
