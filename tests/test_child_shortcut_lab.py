import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

@unittest.skipUnless(os.name=='nt','Windows shortcuts')
class Shortcuts(unittest.TestCase):
    def setUp(self):
        from src import child_msix_lab as guard
        self.g=guard
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src,self.held=guard.shortcut_paths(self.root)
        self.src.parent.mkdir()
        self.raw=bytes.fromhex('4c0000000114020000000000c000000000000046')+bytes(60)
        self.src.write_bytes(self.raw)
        self.expected=guard.fingerprint(self.src)
        self.journal=self.root/'msix-journal.json'
        guard.save(self.journal,dict(identity=dict(family='sample'),shortcut=self.expected))

    def test_roundtrip(self):
        self.assertEqual(self.g.move_shortcut(self.root,self.expected),'disabled')
        self.assertFalse(self.src.exists())
        self.assertEqual(self.g.move_shortcut(self.root,self.expected,True),'restored')
        self.assertEqual(self.g.fingerprint(self.src),self.expected)
        self.assertEqual(self.g.move_shortcut(self.root,self.expected,True),'unchanged')

    def test_user_replacement(self):
        self.g.move_shortcut(self.root,self.expected)
        self.src.write_bytes(b'new')
        with patch.object(self.g,'change',return_value='restored') as restore:
            self.g.finish('sample',self.journal)
            restore.assert_called_once()
        self.assertEqual(self.src.read_bytes(),b'new')
        self.assertTrue(self.journal.exists())
        self.assertEqual(self.held.read_bytes(),self.raw)

    def test_msix_failure_independent(self):
        self.g.move_shortcut(self.root,self.expected)
        with patch.object(self.g,'change',side_effect=OSError()):
            self.g.finish('sample',self.journal)
        self.assertEqual(self.src.read_bytes(),self.raw)
        self.assertTrue(self.journal.exists())

    def test_tampered(self):
        self.g.move_shortcut(self.root,self.expected)
        self.held.write_bytes(self.raw+b'changed')
        self.assertEqual(self.g.move_shortcut(self.root,self.expected,True),'conflict')
        self.assertFalse(self.src.exists())

    def test_hardlink(self):
        self.held.hardlink_to(self.src)
        with self.assertRaises(ValueError):
            self.g.fingerprint(self.src)
    def test_reenabled_before_connect_stops_callback(self):
        from unittest.mock import Mock
        callback=Mock()
        trial=self.g.Trial('OkSpLab.Probe.C'+'a'*32+'_'+'a'*13, callback, shortcut=True)
        trial.root=self.root/'fresh'
        trial.root.mkdir()
        def spawn(*args, **kwargs):
            (trial.root/'ready').touch()
            return Mock(**{'poll.return_value':None})
        with (patch.object(self.g,'worker',side_effect=spawn),
              patch.object(self.g,'idle',return_value=True),
              patch.object(self.g,'verify_disabled',return_value=False)):
            with self.assertRaisesRegex(RuntimeError,'startup settings changed'):
                trial.start()
        callback.assert_not_called()
        self.assertTrue((trial.root/'release').exists())
