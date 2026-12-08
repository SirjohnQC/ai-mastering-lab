import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from mastering_lab.premaster_roles import ROLES, role_of, group_of_role

CASES = {'0 Lead Vocals.wav':'lead_vocal','1 Backing Vocals.wav':'backing_vocal','2 Drums.wav':'drums',
         '3 Bass.wav':'bass','4 Guitar.wav':'guitar','5 Synth.wav':'synth','6 Other.wav':'fx_other',
         'Piano.wav':'keys','Keys.wav':'keys','Organ.wav':'keys','Strings.wav':'strings',
         'Percussion.wav':'percussion','Vocals.wav':'lead_vocal','Harmony Vox.wav':'backing_vocal',
         'BGV.wav':'backing_vocal','Stem 3.wav':'fx_other'}

class PremasterRolesTest(unittest.TestCase):
    def test_roles(self):
        for name, role in CASES.items():
            self.assertEqual(role_of({'file': f'C:/x/{name}'}), role, name)

    def test_category_is_used(self):
        self.assertEqual(role_of({'file': 'C:/x/track.wav', 'category': 'Drums'}), 'drums')

    def test_groups_map_back(self):
        self.assertEqual(group_of_role('backing_vocal'), 'vocals')
        self.assertEqual(group_of_role('keys'), 'other')
        self.assertEqual({group_of_role(r) for r in ROLES}, {'vocals','drums','bass','guitars','other'})

    def test_roles_tuple(self):
        self.assertEqual(ROLES, ('lead_vocal','backing_vocal','drums','percussion','bass','guitar','keys','synth','strings','fx_other'))
