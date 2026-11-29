"""Launch a repeatable desktop fixture; writes observed editor state for review."""
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location('supertext_ui_audit', ROOT / '__main__.py')
if spec is None or spec.loader is None:
    raise RuntimeError('Could not load SuperText')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
folder = ROOT / 'unittests' / 'artifacts' / 'audit-desktop'
nodes = folder / 'nodes'
nodes.mkdir(parents=True, exist_ok=True)
config = folder / 'rtfjournal.ini'
config.write_text(app.BASE_CONFIG_CONST.replace('nodeDir=nodes/', 'nodeDir=' + str(nodes)), encoding='utf-8')
window = app.RTFWindow(str(config), start_mainloop=False)
window.window.geometry('980x600+5+5')
for name, body in {
    'Editor features': 'SuperText editor audit{\\par }Find alpha, ALPHA, and alpha in this document.{\\par }{\\par }' +
        ('This paragraph flows around the editable ASCII box. Its text remains ordinary document text, with word wrapping beside the box and across the page. ' * 6) +
        '{\\par }{\\par }Column editing: Alt-drag a rectangle below.{\\par }row-one:   apple{\\par }row-two:   berry{\\par }row-three: cherry{\\par }{\\par }Attachments: ',
    'Separate wrapping': 'This document keeps its own wrap preference. ' * 12,
}.items():
    (nodes / name).mkdir(exist_ok=True)
    (nodes / (name + '.rtf')).write_text(window.RTF_HEADER + body + '}', encoding='utf-8')
window.populateNodeTree()
window.selectNodePath('Editor features')
window.createEmbeddedFile('2.end', 'large-file.bin', b'x' * (8 * 1024 * 1024))
window.createEmbeddedFile('end-1c', 'edit-me.txt', b'Edit this file externally, then save it.\r\n')
window.text.boxes.create('4.0', 'Editable ASCII box\n\nClick here and type.\nFind alpha here too.', 23, 5)
window.writeCurrentDocument(False)
window.selectNodePath('Separate wrapping')
window.setDocumentTextWrapping(window.active_document, False)
window.selectNodePath('Editor features')

def snapshot():
    document = window.active_document
    def rectangle(widget):
        return [widget.winfo_rootx(), widget.winfo_rooty(), widget.winfo_width(), widget.winfo_height()]
    data = dict(active=document.relative_path, dirty=document.dirty, wrap=document.wrap_text,
                text=document.text.get('1.0', 'end-1c'), editor=rectangle(document.text.widget),
                columns=document.text.columns.rectangle,
                boxes=[dict(text=box['editor'].get('1.0', 'end-1c'), frame=rectangle(box['frame']),
                            editor=rectangle(box['editor'])) for box in document.text.boxes.boxes.values()],
                attachments=[dict(filename=a['filename'], opened_path=a.get('opened_path'),
                                  reference=a.reference) for a in document.embedded_files.values()],
                tabs=[dict(name=d.relative_path, wrap=d.wrap_text) for d in window.open_documents.values()])
    (folder / 'observed-state.json').write_text(json.dumps(data, indent=2), encoding='utf-8')
    window.window.after(750, snapshot)

window.window.after(750, snapshot)
window.window.mainloop()
