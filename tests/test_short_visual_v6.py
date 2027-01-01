"""Approved static-cut standard, no actual provider/Telegram/YouTube calls."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import common
import short_visual_standard as v6
from motion_director import apply_direction, needs_review, validate_bound
from semantic_motion import restore
from remotion_preview import select
from art_bridge import validate_unique_bases, DuplicateBaseError
from local_video import LocalVideoLibrary

LINES = [
 'Inspect this little component.', 'The board is tiny.', 'A ferrite bead is useful.',
 'Its impedance varies with frequency.', 'It limits high frequency noise.',
 'While letting the useful signal through.',
 *['A detail in context.']*8,
 'At 375 megahertz.', 'The measured noise reduction was',
 'thirteen decibels on a five centimeter trace',
 'and just two on a twenty centimeter trace.',
 *['An illustrated detail.']*10,
 'Share this explanation.'
]
# 28 shots x 2.5 = 70 s; 7 shots = 25%.
def fixture(lines=LINES):
    scenes=[dict(narration=s) for s in lines]
    words=[(w,i*2.5+j*.22,i*2.5+j*.22+.18)
           for i,s in enumerate(lines) for j,w in enumerate(s.split())]
    audio=dict(words=words,durs=[2.5]*len(lines))
    return scenes,audio

def edits():
    return [dict(start=3,end=6,rig={'type':'ferrite_filter'}),
            dict(start=14,end=18,rig={'type':'ferrite_trace'}),
            *[dict(shot=i,kind='hold',subject='PCB',action=f'Illustrated composition {i} of the device in context.')
              for i in range(len(LINES)) if i not in {*range(3,6),*range(14,18)}]]

class VisualV6(unittest.TestCase):
    def setUp(self):
        self.scenes,self.audio=fixture()
        with patch('llm.ask_json',side_effect=AssertionError('unexpected model')):
            self.beats=v6.plan(self.scenes,self.audio,dict(codex_smart=True))

    def test_plan_and_restore_keep_clock_without_gestures(self):
        self.assertTrue(all(b['kind']=='hold' for b in self.beats))
        self.assertTrue(needs_review(self.beats,physical=True))
        result=apply_direction(self.beats,edits(),physical=True)
        self.assertFalse(needs_review(result,physical=True))
        validate_bound(result,self.audio['words'],30)
        self.assertEqual([b['line'] for b in result],[b['line'] for b in self.beats])
        self.assertEqual([b['frames'] for b in result],[b['frames'] for b in self.beats])
        self.assertEqual(result[0]['kind'],'hold')
        self.assertEqual(result[5]['rig']['offset'],150)
        self.assertEqual(result[17]['rig']['total_frames'],300)
        self.assertGreaterEqual(sum(b['frames'] for b in result if b['kind']=='mechanism')/sum(b['frames'] for b in result),.2)
        p,_,_=restore(self.scenes,self.audio['durs'],(result,list(range(len(result)))))
        m=object.__new__(LocalVideoLibrary)
        for i in [0,4,15]:
            b=result[i]
            row={'motion':dict(kind=b['kind'],subject=b['subject'],caption_zone='bottom')}
            actual=m._motion(row,p[i]['_motion_request'])
            self.assertEqual(actual['director_version'],6)
        picked=select(result)
        self.assertTrue({0,4,16}.issubset(picked))
        self.assertLessEqual(sum(result[i]['duration'] for i in picked),12)

    def test_bad_direction_is_blocked(self):
        for decision in ([],edits()[:1],edits()+[dict(shot=2,kind='hand_reach')],
                         [dict(start=0,end=3,rig={'type':'ferrite_filter'}),edits()[1]],
                         [dict(start=3,end=6,rig={'type':'ferrite_trace'}),edits()[1]],
                         [dict(start=3,end=12,rig={'type':'ferrite_filter'}),edits()[1]]):
            with self.subTest(decision=decision),self.assertRaises(ValueError):
                apply_direction(self.beats,decision,physical=True)
        with self.assertRaises(ValueError):
            apply_direction(self.beats,edits()[:2],physical=True)
        valid=apply_direction(self.beats,edits(),physical=True)
        valid[4]=dict(valid[4],rig=dict(valid[4]['rig'],offset=0))
        self.assertTrue(needs_review(valid,physical=True))

    def test_generic_infographic_grounded_in_spoken_order(self):
        generic=[dict(start=3,end=6,rig={'type':'infographic','phrases':['impedance varies with frequency','high frequency noise','useful signal']}),
                 *edits()[1:]]
        valid=apply_direction(self.beats,generic,physical=True)
        self.assertEqual(valid[3]['rig']['type'],'infographic')
        generic[0]['rig']['phrases'][0]='noise doubles'
        with self.assertRaises(ValueError):
            apply_direction(self.beats,generic,physical=True)

    def test_reuse_plate_only_within_one_insert(self):
        beats=apply_direction(self.beats,edits(),physical=True)
        rows=[dict(sha256=f'{i:064x}',motion={'caption_zone':'bottom'}) for i in range(len(beats))]
        rows[4]['sha256']=rows[3]['sha256']
        validate_unique_bases(beats,rows)
        rows[15]['sha256']=rows[3]['sha256']
        with self.assertRaises(DuplicateBaseError):
            validate_unique_bases(beats,rows)

    @unittest.skipUnless(os.getenv('MUZALIN_REMOTION_QA')=='1','isolated real browser')
    def test_render_freezes_hold_and_draws_each_insert(self):
        import subprocess
        import remotion_visual
        from shot_beats import verify_object_motion
        beats=apply_direction(self.beats,edits(),physical=True)
        indices=[0,4,16]
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            # Moving test source proves v6 render actually freezes artwork, not just
            # that a still-color source appears still.
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                            'testsrc2=s=360x640:r=30:d=3','-c:v','libx264','-pix_fmt','yuv420p',
                            str(root/'plate.mp4')],check=True)
            lib=object.__new__(LocalVideoLibrary)
            motions=[lib._motion({'motion':dict(kind=beats[i]['kind'],subject=beats[i]['subject'],caption_zone='bottom')},beats[i]) for i in indices]
            counts=[beats[i]['frames'] for i in indices]
            remotion_visual.render(root,['plate.mp4']*3,counts,360,640,30,[False]*3,motions=motions)
            verify_object_motion(root/'silent.mp4',motions,counts,30)
            # Check first & last frames of held illustration: H264 noise may vary,
            # but a moving test source would show a large difference.
            from PIL import Image,ImageChops
            for j in (0,counts[0]-1):
                subprocess.run(['ffmpeg','-v','error','-i',str(root/'silent.mp4'),'-vf',f'select=eq(n\\,{j})','-frames:v','1',str(root/f'{j}.png')],check=True)
            a,b=(Image.open(root/f'{j}.png').convert('RGB') for j in (0,counts[0]-1))
            self.assertLess(sum(ImageChops.difference(a,b).convert('L').histogram()[16:])/a.width/a.height,.01)
            dest=os.getenv('MUZALIN_REMOTION_QA_OUTPUT')
            if dest:
                import shutil
                Path(dest).mkdir(exist_ok=True,parents=True)
                shutil.copy(root/'silent.mp4',Path(dest)/'short-v6-synthetic.mp4')

    def test_subtitles_stay_upright_and_change_weight(self):
        import subs
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'subs.ass'
            subs.build_ass([('Tiny',0,.3),('bead',.3,.7)],out,1080,1920,72,100,keywords=['bead'],
                           keyword_pulse=True,varied_weight=True)
            data=out.read_text()
        self.assertIn(r'\b700',data)
        self.assertIn(r'\b0',data)
        self.assertNotIn(r'\frz',data)

    def test_explicit_replan_retains_voice_and_is_idempotent(self):
        import art_bridge as art
        from test_art_bridge import MemoryGitHub,CFG
        import worker
        db = MemoryGitHub()
        bridge=art.Bridge(CFG,session=db,token='fixture')
        job=dict(id='fixture',kind='short',draft={'scenes':self.scenes},voice_artifact_run_id=17)
        voice=b'fixture track'
        raw=art.canonical(self.audio)
        binding=dict(job_id=job['id'],draft_id=art.draft_id(job),voice_run_id=17,orientation='portrait',
                     epoch=0,motion_version=5,voice_sha256=art.sha256(voice).hexdigest(),
                     timing_sha256=art.sha256(raw).hexdigest(),smart={'motion':'fixture'},direction='e'*64)
        old={'binding':binding,'beats':[dict(b,director_version=5,kind='hand_reach') for b in self.beats]}
        ref={k:binding[k] for k in ('job_id','draft_id','voice_run_id')}
        ref.update(key=art.digest(binding),digest=art.digest(old),motion_version=5)
        db.files[bridge._path(ref['key'],'request.json'),None]=art.canonical(old)
        def fetch(*args,**kwargs):
            path=Path(args[args.index('-D')+1])
            (path/'narration.mp3').write_bytes(voice)
            (path/'audio_manifest.json').write_bytes(raw)
            (path/'result.json').write_bytes(art.canonical(dict(ok=True,mode='voice',job_id=job['id'],draft_id=ref['draft_id'])))
        with patch.object(common,'gh',side_effect=fetch) as gh, patch('llm.ask_json') as ask:
            self.assertEqual(bridge.pending_short(ref,job),(ref,None))
            gh.assert_not_called()
            job['art_replan_v6']=True
            new,_=bridge.pending_short(ref,job)
            self.assertNotEqual(ref['key'],new['key'])
            self.assertTrue(new['motion_review'])
            new2,_=bridge.pending_short(ref,job)
            self.assertEqual(new,new2)
            review=bridge._json('/contents/motion/'+new['key']+'/plan.json',limit=art.CONTROL_BYTES,raw=True)
            self.assertEqual(review['binding']['motion_version'],6)
            self.assertEqual(review['binding']['voice_sha256'],binding['voice_sha256'])
            self.assertEqual(review['binding']['timing_sha256'],binding['timing_sha256'])
            self.assertEqual(review['binding']['supersedes'],ref['key'])
            self.assertNotIn('direction',review['binding'])
            self.assertTrue(all(b['kind']=='hold' and b['director_version']==6 for b in review['beats']))
            self.assertEqual(bridge.bound_request(ref),old)
            ask.assert_not_called()
