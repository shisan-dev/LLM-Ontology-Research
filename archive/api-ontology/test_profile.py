import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import profile_store as p

class ProfileTests(unittest.TestCase):
    def test_save_and_no_secret_in_preferences(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'PREFS',Path(d)/'profile.json'), patch.object(p,'store_key') as store:
            result=p.save({'name':'研究者','model':'glm-4.6','key':'test-only-key'})
            store.assert_called_once_with('test-only-key')
            self.assertTrue(result['has_key'])
            self.assertNotIn('test-only-key',p.PREFS.read_text())
            self.assertNotIn('key',result)
            self.assertEqual(p.PREFS.stat().st_mode & 0o777,0o600)
    def test_update_without_replacing_key(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'PREFS',Path(d)/'profile.json'), patch.object(p,'store_key') as store:
            p.save({'name':'A','model':'glm-4.6','key':'test-key'})
            p.save({'name':'B','model':'glm-4.6','key':''})
            self.assertEqual(store.call_count,1)
            self.assertTrue(p.load()['has_key'])
    def test_keychain_error_does_not_claim_saved(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'PREFS',Path(d)/'profile.json'), patch.object(p,'store_key',side_effect=ValueError('locked')):
            with self.assertRaises(ValueError): p.save({'name':'A','model':'glm-4.6','key':'test-key'})
            self.assertFalse(p.load()['has_key'])
    def test_remove(self):
        with tempfile.TemporaryDirectory() as d, patch.object(p,'PREFS',Path(d)/'profile.json'), patch.object(p,'store_key'), patch.object(p,'delete_key') as delete:
            p.save({'name':'A','model':'glm-4.6','key':'test-key'})
            self.assertFalse(p.remove()['has_key']); delete.assert_called_once()

if __name__=='__main__': unittest.main()
