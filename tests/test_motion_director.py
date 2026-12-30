"""Offline v1 migration, motion direction and immutable order checks."""
from pathlib import Path
import unittest
from unittest.mock import patch

from test_core import common
from test_art_bridge import MemoryGitHub, CFG
import art_bridge as art
import motion_director as director
from shot_beats import verify_object_motion


def fixture():
    # Speech timing is synthetic. The important actions span phrase boundaries.
    lines = ['Dishwasher rack', 'Check the float switch', 'See the valve', 'Look below',
             'The float is down', 'Water enters', 'If the water rises too high',
             'It lifts the float', 'The switch breaks the circuit', 'The valve closes',
             'The water stops flowing', 'Water drains', 'away', 'Still up',
             'Plastic wedged under it', 'Press start', 'The tub stays dry', 'Share this']
    words = [(word, 2*i+j*.21, 2*i+j*.21+.18)
             for i, line in enumerate(lines) for j,word in enumerate(line.split())]
    return [dict(narration=line) for line in lines], dict(words=words,durs=[2]*len(lines))


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.session = MemoryGitHub()
        self.bridge = art.Bridge(CFG,session=self.session,token='fixture')
        self.binding = dict(job_id='j',draft_id='a'*64,voice_run_id=17,orientation='portrait',
                            epoch=0,motion_version=2)
        self.still = [dict(kind='hold', cue=0., frames=60, fps=30, duration=2)]*26

    def test_quarantine_and_review(self):
        bridge = self.bridge
        ref = bridge.directed(self.binding,lambda:self.still)
        self.assertTrue(ref['motion_review'])
        self.assertEqual(bridge.status(ref),(ref,None))
        self.assertFalse(any('/queue/' in path for path,_ in self.session.files))
        self.assertEqual(bridge.directed(self.binding,self.fail),ref)
        path = '/contents/motion/'+ref['key']+'/direction.json'
        answer = dict(approved=True,plan_digest='a'*64,
                      edits=[dict(shot=i,kind='cutaway') for i in range(26) if i % 4 != 3])
        self.session.files[path,None] = art.canonical(answer)
        with self.assertRaises(art.BridgeError):
            bridge.status(ref)
        answer['plan_digest'] = ref['digest']
        self.session.files[path,None] = art.canonical(answer)
        updated,receipt = bridge.status(ref)
        self.assertIsNone(receipt)
        self.assertNotEqual(updated['key'],ref['key'])
        self.assertEqual(bridge.status(ref)[0],updated)
        self.assertGreater(director.coverage(bridge.bound_request(updated)['beats']),.7)
        for bad in [[dict(shot=0,kind='spin')], [dict(shot=0,kind='reveal',cue=2)],
                    [dict(shot=0,kind='reveal')]*19]:
            with self.assertRaises(ValueError):
                director.apply_direction(self.still,bad)
        with self.assertRaises(ValueError):
            verify_object_motion(None, self.still, [60]*26, 30)

    def test_insufficient_action_time_and_cue(self):
        late = [dict(b, kind='spin',cue=1.5) for b in self.still]
        self.assertAlmostEqual(director.coverage(late),.25)
        self.assertTrue(director.needs_review(late))
        with self.assertRaises(art.BridgeError):
            self.bridge.publish(self.binding, lambda:late)
        self.assertFalse(self.session.files)

    def test_replan_uses_the_same_approved_voice_once(self):
        scenes,audio = fixture()
        job = dict(kind='short',id='j',draft=dict(scenes=scenes),voice_artifact_run_id=17)
        voice = b'fixture'
        raw = art.canonical(audio)
        binding = dict(self.binding, draft_id=art.draft_id(job), voice_sha256=art.sha256(voice).hexdigest(),
                       timing_sha256=art.sha256(raw).hexdigest())
        binding.pop('motion_version')
        old = self.bridge.publish(binding,lambda:self.still)

        def fetch(*args,**kwargs):
            root = Path(args[args.index('-D')+1])
            (root/'result.json').write_bytes(art.canonical(dict(mode='voice',ok=True,job_id='j',
                                                               draft_id=art.draft_id(job))))
            (root/'audio_manifest.json').write_bytes(raw)
            (root/'narration.mp3').write_bytes(voice)

        with patch.object(common,'gh',side_effect=fetch) as gh, patch('llm.ask_json') as ask:
            new, receipt = self.bridge.pending_short(old,job)
            self.assertIsNone(receipt)
            self.assertEqual(self.bridge.pending_short(new,job),(new,None))
            gh.assert_called_once()
            ask.assert_not_called()
            self.assertNotEqual(new['key'],old['key'])
            self.assertEqual(new['voice_run_id'],old['voice_run_id'])
            self.assertEqual(self.bridge.bound_request(old)['beats'],self.still)
            plan = self.bridge.bound_request(new)['beats']
            director.validate_bound(plan,audio['words'],30)
            self.assertEqual(plan[12]['rig']['offset'],720)
            self.assertEqual(plan[12]['rig']['events']['drain'],666)
            self.assertEqual(sum(b['frames'] for b in plan),1080)
            plan[12]['rig']['offset'] += 2
            with self.assertRaises(ValueError):
                director.validate_bound(plan,audio['words'],30)
            voice = b'wrong'
            with self.assertRaises(art.BridgeError):
                self.bridge.pending_short(old,job)

    def test_missing_mechanical_evidence(self):
        _,data = fixture()
        self.assertIsNone(director.float_events([w for w in data['words'] if w[0]!='drains'],30))
        self.assertIsNone(director.float_events([w for w in data['words'] if w[0]!='wedged'],30))

    def test_anime_opening_and_insert_budget_on_voice_clock(self):
        scenes, audio = fixture()
        beats = director.direct(scenes, audio, {})
        self.assertIn('anime', beats[0]['art'])
        self.assertNotIn('rig', beats[0])
        self.assertTrue(any(b['kind'] == 'mechanism' for b in beats))
        self.assertLess(sum(b['frames'] for b in beats if 'rig' in b)*2,
                        sum(b['frames'] for b in beats))
        self.assertTrue(any('rig' not in b for b in beats[13:15]))
        director.validate_bound(beats, audio['words'], 30)
        rig = next(b for b in beats if 'rig' in b)
        with self.assertRaises(ValueError):
            director.validate_bound([dict(b, kind='hold', rig=None) if b is rig else b
                                     for b in beats], audio['words'], 30)

    def test_strict_majority_is_time_not_shot_count(self):
        anime = dict(kind='hold', frames=30)
        rig = dict(kind='mechanism', frames=60)
        with self.assertRaises(ValueError):
            director._check_mix([anime, anime, rig])
        with self.assertRaises(ValueError):
            director._check_mix([rig, anime, anime, anime])
        director._check_mix([anime, rig, anime, anime])

    def test_other_topic_preserves_physical_evidence_and_static_gate(self):
        audio = dict(words=[('The',0,.1),('wheel',.2,.3),('rotates',.4,.7)], durs=[2])
        plan = director.direct([dict(narration='The wheel rotates')], audio, {'_local_motion_only': True})
        self.assertEqual(plan[0]['kind'], 'spin')
        self.assertIn('anime', plan[0]['art'])
        audio['words'] = [('A',0,.1),('wheel',.2,.4)]
        plan = director.direct([dict(narration='A wheel')], audio, {'_local_motion_only': True})
        self.assertEqual(plan[0]['kind'], 'reveal')
        self.assertFalse(director.needs_review(plan))

    def test_coverage_separates_reveals_from_rig_time(self):
        from shot_beats import visual_coverage
        rows = [dict(art_direction='brand_anime', duration=d, motion=k, visual_gap_seconds=0)
                for k, d in [('reveal', 1), ('spin', 2), ('mechanism', 2)]]
        report = visual_coverage(rows)
        self.assertEqual(report['anime_percent'], 60)
        self.assertEqual(report['reveal_seconds'], 1)
