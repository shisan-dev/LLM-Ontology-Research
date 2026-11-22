import unittest, tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock
import profile_store as p
import web_server as w
class ProviderTests(unittest.TestCase):
 def test_official_route(self):
  with patch.object(w.run,'make_opener') as op:
   op.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
   w.call_model('test','fake','deepseek-v4-flash','deepseek')
   import json
   self.assertEqual(json.loads(op.return_value.open.call_args.args[0].data)['thinking'],{'type':'disabled'})
   self.assertEqual(op.return_value.open.call_args.args[0].full_url,'https://api.deepseek.com/chat/completions')
 def test_switch_requires_new_key(self):
  with tempfile.TemporaryDirectory() as d, patch.object(p,'PREFS',Path(d)/'p.json'), patch.object(p,'store_key'):
   p.save({'model':'glm-4.6','key':'fake'})
   with self.assertRaises(ValueError): p.save({'provider':'deepseek','model':'deepseek-v4-flash'})
   r=p.save({'provider':'deepseek','model':'deepseek-v4-flash','key':'new-fake'})
   self.assertEqual(r['provider'],'deepseek')
 def test_wrong_model_rejected(self):
  with tempfile.TemporaryDirectory() as d, patch.object(p,'PREFS',Path(d)/'p.json'), patch.object(p,'store_key'):
   with self.assertRaises(ValueError): p.save({'provider':'deepseek','model':'glm-4.6','key':'fake'})
