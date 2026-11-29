"""Repeatable loading benchmark; no timing thresholds in the unit tests."""
import json
from pathlib import Path
import sys
import tempfile
import time
import tracemalloc
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import unittests.test_app_functionality as fixtures


def measure(action):
    tracemalloc.start()
    started = time.perf_counter()
    action()
    elapsed = time.perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return dict(seconds=round(elapsed, 4), peak_allocated_bytes=peak)


with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    nodes = directory / 'nodes'
    nodes.mkdir()
    fixtures.make_config(directory / 'rtfjournal.ini', nodes)
    with mock.patch.object(fixtures.app, 'Clipboard', fixtures.FakeClipboard):
        window = fixtures.app.RTFWindow(str(directory / 'rtfjournal.ini'), start_mainloop=False, start_worker=False)
    window.window.withdraw()
    try:
        (nodes / 'large').mkdir()
        payload_size = 16 * 1024 * 1024
        source = nodes / 'large.rtf'
        source.write_text(window.RTF_HEADER + 'Visible note text '
                          + r'{\*\supertextfile {\supertextfilename 6269672e62696e}{\supertextdata '
                          + (b'x' * payload_size).hex() + '}}}', encoding='utf-8')
        initial_size = source.stat().st_size
        window.populateNodeTree()
        legacy = measure(lambda: window.selectNodePath('large'))
        window.writeCurrentDocument(False)
        reference = measure(window.reloadCurrentDocument)
        result = dict(payload_bytes=payload_size, legacy_rtf_bytes=initial_size,
                      saved_rtf_bytes=source.stat().st_size, legacy_lazy_load=legacy,
                      companion_reference_load=reference)
        output = Path(__file__).parent / 'artifacts' / 'attachment-benchmark.json'
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result, indent=2))
    finally:
        window.window.destroy()
