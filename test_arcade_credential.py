import os, subprocess, tempfile, unittest
from unittest.mock import patch
from arcade_credential import load

@unittest.skipUnless(os.name=='nt','Windows user encryption')
class CredentialTest(unittest.TestCase):
    def test_desktop_environment_without_key(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'LOCALAPPDATA':tmp}):
            os.environ.pop('OPENAI_API_KEY',None)
            subprocess.run(['powershell.exe','-NoProfile','-Command',"$p=Join-Path $env:LOCALAPPDATA 'AfterHoursArcade'; md $p | Out-Null; [IO.File]::WriteAllText((Join-Path $p 'openai.user.dpapi'), (ConvertFrom-SecureString (ConvertTo-SecureString 'dummy-test-only' -AsPlainText -Force)))"], check=True)
            load(); self.assertEqual(os.environ.get('OPENAI_API_KEY'),'dummy-test-only')
