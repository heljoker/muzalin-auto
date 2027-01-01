"""Deterministic physical binding and offline worker/Remotion acceptance."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from test_core import build, common, long_form, pipeline, worker
import semantic_motion
import art_bridge
from test_art_bridge import MemoryGitHub

LINES = ['The rear wheel rotates.', 'The rear wheel drives the motor.']
RESULT = {'shots': [{'i':0,'subject':'rear wheel','action':'rotates','kind':'spin'},
                    {'i':1,'subject':'rear wheel','action':'drives','kind':'transfer'}]}
WORDS = [(word, i*2+j*.28, i*2+j*.28+.23)
         for i,line in enumerate(LINES) for j,word in enumerate(line.split())]


def ffmpeg(*args):
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y',*map(str,args)],check=True)


class MotionPlanTests(unittest.TestCase):
    def test_motion_captions_keep_upright_text_and_kinetic_emphasis(self):
        import subs
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'captions.ass'
            subs.build_ass([('Rotor', .01, .25), ('spins', .26, .55), ('wheel', 1.05, 1.35)],
                           path, 1080, 1920, 72, 300, keywords=['rotor', 'wheel'],
                           keyword_pulse=True, motion_captions=[(1, 'top', 'rotor'), (1, 'bottom', 'wheel')])
            ass = path.read_text(encoding='utf-8')
            self.assertNotIn(r'\i1', ass)
            self.assertNotIn(r'\fr', ass)
            self.assertIn(r'\an8', ass)
            self.assertIn(r'\an2', ass)
            self.assertIn(r'\fscy115', ass)

    def test_final_words_recover_empty_queries_and_reject_invented_wheel(self):
        scenes = [dict(narration=line, visual_query='') for line in LINES]
        with patch.object(semantic_motion.llm,'ask_json',return_value=RESULT) as ask:
            shots,durs,parents = semantic_motion.prepare(scenes,[2,2],WORDS,{})
            self.assertEqual([s['visual_query'] for s in shots],['rear wheel rotates','rear wheel drives'])
            self.assertEqual([s['_motion_request']['kind'] for s in shots],['spin','transfer'])
            self.assertEqual((durs,parents),([2.,2.],[0,1]))
            self.assertIn('The rear wheel drives',ask.call_args.args[0])
        wrong = {'shots': [RESULT['shots'][0],dict(RESULT['shots'][1],subject='front wheel')]}
        with patch.object(semantic_motion.llm,'ask_json',return_value=wrong):
            with self.assertRaisesRegex(ValueError,'не подтверждён'):
                semantic_motion.prepare(scenes,[2,2],WORDS,{})

    def test_motion_needs_an_explicit_action_and_enough_remaining_frames(self):
        lines = ['The membrane vibrates.', 'The LED blinks.', 'The balloon expands.',
                 'The seal contracts.', 'The motor does not vibrate.', 'The light might pulse.']
        rows = semantic_motion._literal_plan(lines)['shots']
        self.assertEqual([r['kind'] for r in rows], ['vibrate', 'pulse', 'expand', 'contract', 'hold', 'hold'])
        words = [('The', 0., .2), ('membrane', .2, .8), ('vibrates.', .81, .99)]
        with patch.object(semantic_motion.llm, 'ask_json', return_value={'shots': rows[:1]}) as ask:
            plan, _, _ = semantic_motion.prepare([{'narration': lines[0]}], [1.], words, {})
            self.assertEqual(plan[0]['_motion_request']['kind'], 'hold')
            self.assertFalse(ask.call_args.kwargs['lightweight'])
            check = ask.call_args.kwargs['check']
            self.assertFalse(check({'shots': [dict(rows[0], kind='contract')]}))

    def test_caption_breaks_preserve_terms_units_and_clause_starts(self):
        from subs import _groups
        def captions(line):
            words = [(word, .2*i, .2*i+.18) for i, word in enumerate(line.split())]
            return [' '.join(x[0] for x in group)
                    for group in _groups(words, 3, lambda _: 40, [], [], {('rear', 'wheel')})]
        self.assertEqual(captions('Look at the rear wheel'), ['LOOK AT', 'THE REAR WHEEL'])
        self.assertEqual(captions('It makes 268 horsepower'), ['IT MAKES', '268 HORSEPOWER'])
        self.assertEqual(captions('It spins but stays cool'), ['IT SPINS', 'BUT STAYS COOL'])

    def test_motion_qa_ignores_background_activity_and_intentional_holds(self):
        from shot_beats import MotionDefect, verify_object_motion, visual_coverage
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'activity.mp4'
            ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=256x256:r=30:d=1',
                   '-vf', 'drawbox=x=0:y=0:w=128:h=256:color=black:t=fill', path)
            moving = dict(kind='spin', box=[.55, .1, .4, .8], cue=.1)
            frozen = dict(moving, box=[.05, .1, .4, .8])
            with self.assertRaisesRegex(MotionDefect, 'планах: 2') as error:
                verify_object_motion(path, [moving, frozen], [15, 15], 30)
            self.assertEqual(error.exception.shots, [2])
            scores = verify_object_motion(path, [moving, dict(kind='hold')], [15, 15], 30)
            self.assertGreater(scores[0], 0.)
            self.assertIsNone(scores[1])
            coverage = visual_coverage([dict(duration=.5, sha256='fixture', motion=kind,
                                             visual_gap_seconds=0, motion_changed_fraction=score)
                                        for kind, score in zip(['spin', 'hold'], scores)])
            self.assertEqual((coverage['motion_percent'], coverage['hold_seconds']), (50., .5))

    def test_route_from_other_wheel_is_refused(self):
        from local_video import LocalVideoLibrary
        adapter = LocalVideoLibrary.__new__(LocalVideoLibrary)
        request = dict(subject='rear wheel',kind='transfer',cue=.84)
        motion = dict(subject='rear wheel',kind='transfer',caption_zone='top',
                      box=[.15,.47,.15,.17],route=[[.70,.55],[.60,.56]])
        with self.assertRaisesRegex(ValueError,'originate'):
            adapter._motion(dict(motion=motion),request)
        with self.assertRaisesRegex(ValueError,'subject'):
            adapter._motion(dict(motion=dict(motion,subject='front wheel')),request)


@unittest.skipUnless(os.getenv('MUZALIN_REMOTION_QA') == '1','isolated browser run')
class MotionWorkerTests(unittest.TestCase):
    def test_expansion_contraction_oscillation_and_light_pulse(self):
        import remotion_visual
        from shot_beats import verify_object_motion
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sprite = root/'layer.png'
            image = Image.new('RGBA', (128, 128))
            ImageDraw.Draw(image).ellipse((6, 6, 122, 122), fill='#FF8A65', outline='#94A3B8', width=8)
            image.save(sprite)
            ffmpeg('-f', 'lavfi', '-i', 'color=0x101827:s=320x480:r=30',
                   '-frames:v', '30', '-pix_fmt', 'yuv420p', root/'still.mp4')
            motions = [dict(kind=kind, box=[.2, .3, .3, .2], cue=.2, spin=False, file=str(sprite))
                       for kind in ('expand', 'contract', 'vibrate', 'pulse', 'reveal')]
            counts = [30]*len(motions)
            remotion_visual.render(root, ['still.mp4']*len(counts), counts, 320, 480, 30, [True]*len(counts), motions=motions)
            scores = verify_object_motion(root/'silent.mp4', motions, counts, 30)
            self.assertTrue(all(score > 0 for score in scores))

    def test_float_across_anime_cuts(self):
        import motion_director
        import remotion_visual
        from shot_beats import verify_object_motion
        from test_motion_director import fixture
        scenes, audio = fixture()
        beats = motion_director.direct(scenes, audio, {})
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ffmpeg('-f', 'lavfi', '-i', 'color=0x101827:s=360x640:r=30',
                   '-frames:v', '60', '-pix_fmt', 'yuv420p', root/'still.mp4')
            layer = root/'detail.png'
            Image.new('RGBA', (100, 100), '#ff7959').save(layer)
            motions = [dict(kind=b['kind'], box=[.08,.23,.84,.48], cue=b['cue'],
                            rig=b.get('rig'), variant=i % 4, file=str(layer))
                       for i, b in enumerate(beats)]
            counts = [b['frames'] for b in beats]
            remotion_visual.render(root, ['still.mp4']*len(beats), counts, 360, 640, 30,
                                   [True]*len(beats), motions=motions)
            scores = verify_object_motion(root/'silent.mp4', motions, counts, 30)
            self.assertTrue(all(score > 0 for score in scores))

    def test_real_worker_at_1080p_in_both_formats(self):
        destination = Path(os.environ['MUZALIN_REMOTION_QA_OUTPUT'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for kind,orientation,w,h in [('short','portrait',1080,1920),('long','landscape',1920,1080)]:
                with self.subTest(kind=kind):
                    self.run_format(root/kind,destination,kind,orientation,w,h)

    def run_format(self,root,destination,kind,orientation,w,h):
        root.mkdir()
        catalog = root/'catalog'
        catalog.mkdir()
        rotor = Image.new('RGBA',(220,220))
        d = ImageDraw.Draw(rotor)
        d.ellipse((5,5,215,215),fill='#24344B',outline='#94A3B8',width=8)
        for a in range(0,360,72):
            d.arc((30,30,190,190),a,a+32,fill='#38BDF8',width=19)
        d.line((110,25,110,110),fill='#FF8A65',width=9)
        d.ellipse((96,96,124,124),fill='#F3F6FB')
        rotor.save(catalog/'rotor.png')
        rows = []
        for i,spec in enumerate(RESULT['shots']):
            frame = Image.effect_noise((w,h),22).point(lambda v: int(v*.70))
            frame = Image.merge('RGB',(frame,frame.point(lambda v:v+11),frame.point(lambda v:v+24)))
            d = ImageDraw.Draw(frame)
            d.rounded_rectangle((int(w*.11),int(h*.33),int(w*.88),int(h*.68)),
                                34,outline='#94A3B8',width=6)
            d.rounded_rectangle((int(w*.60),int(h*.46),int(w*.78),int(h*.60)),
                                18,fill='#24344B',outline='#FF8A65',width=6)
            d.line((int(w*.24),int(h*.63),int(w*.66),int(h*.63)),fill='#526579',width=4+i*6)
            still = root/f'{i}.jpg'
            frame.save(still,quality=88)
            clip = catalog/f'shot-{i}.mp4'
            ffmpeg('-loop','1','-i',still,'-t','2','-r','30','-c:v','libx264','-pix_fmt','yuv420p',clip)
            digest = sha256(clip.read_bytes()).hexdigest()
            motion = dict(subject=spec['subject'],kind=spec['kind'],caption_zone='top' if i==0 else 'bottom',
                          file='rotor.png',spin=True,sha256=sha256((catalog/'rotor.png').read_bytes()).hexdigest(),
                          box=[.15,.39,.19,.24])
            if i:
                motion['route'] = [[.25,.51],[.39,.49],[.60,.51],[.69,.53]]
            rows.append(dict(id=f'fixture-{i}',file=clip.name,sha256=digest,approved=True,
                             rights='original',creator='CI fixture',license='Original fixture',
                             style='brand_anime',orientation=orientation,tags='rear wheel '+spec['action'],
                             motion=motion))
        (catalog/'clips.json').write_text(json.dumps(dict(version=1,clips=rows)))
        voice = root/'voice'
        voice.mkdir()
        # Match the 70% action gate with verbs starting at 0.54s in each shot.
        timings = [(word, i*2+j*.18, i*2+j*.18+.16)
                   for i,line in enumerate(LINES) for j,word in enumerate(line.split())] if kind == 'short' else WORDS
        (voice/'audio_manifest.json').write_text(json.dumps(dict(durs=[2,2],words=timings)))
        ffmpeg('-f','lavfi','-i','sine=frequency=270:sample_rate=48000:duration=4',
               '-af','volume=0.08',voice/'narration.mp3')
        scenes = [dict(narration=line,visual_query='',visual_type='animated') for line in LINES]
        draft = dict(title='Wheel motion',description='Synthetic mechanism fixture',scenes=scenes,
                     chapters=[dict(title='Mechanism',paragraphs=scenes)])
        job = dict(id='motion-fixture',kind=kind,topic={'title':'Wheel motion'},draft=draft,
                   voice_only=True,voice_artifact_run_id=21)
        (voice/'result.json').write_text(json.dumps(dict(ok=True,mode='voice',job_id=job['id'],
                                                       draft_id=worker._draft_id(job))))
        settings = dict(width=w,height=h,font_size=round(h*.036),margin_v=round(h*.09),
                        min_seconds=4,max_seconds=5)
        cfg = {kind:settings,'video_sources':dict(brand_anime_only=True,anime_renderer='remotion',
                               semantic_motion=True,local_library_root=str(catalog))}
        cfg['art_bridge_repo'] = 'fixture/art'
        session = MemoryGitHub()
        bridge = art_bridge.Bridge(cfg,session=session,token='fixture')
        with patch.object(semantic_motion.llm,'ask_json',return_value=RESULT):
            # This two-shot fixture is a legacy semantic catalog, not a v6
            # direction response. Keep receipt and materialization checks real.
            if kind == 'short':
                binding = dict(version=1, job_id=job['id'], draft_id=worker._draft_id(job),
                               orientation=orientation, voice_run_id=21, epoch=0,
                               voice_sha256=art_bridge.file_digest(voice/'narration.mp3'),
                               timing_sha256=art_bridge.file_digest(voice/'audio_manifest.json'))
                ref = bridge.publish(binding, lambda: semantic_motion.serialize(
                    scenes, [2,2], timings, cfg, private=True))
            else:
                ref = worker._create_art_request(job,cfg,voice,bridge,21)
        commit = 'a'*40
        prefix = bridge._path(ref['key'],'catalog/')
        files = {}
        for file in catalog.iterdir():
            if file.name == 'clips.json':
                continue
            content = file.read_bytes()
            session.files[prefix+file.name,commit] = content
            files[file.name] = dict(bytes=len(content),sha256=sha256(content).hexdigest())
        manifest = art_bridge.canonical({'version':1,'request_digest':ref['digest'],'files':files,
                                        'clips':[dict(row,shot=i) for i,row in enumerate(rows)]})
        session.files[prefix+'manifest.json',commit] = manifest
        session.files[bridge._path(ref['key'],'receipt.json'),None] = art_bridge.canonical({
            'approved':True,'request_digest':ref['digest'],'commit':commit,
            'catalog_sha256':sha256(manifest).hexdigest()})
        job['art_request'],job['art_receipt'] = bridge.status(ref)
        def fetch(*args,**kw):
            import shutil
            shutil.copytree(voice,Path(args[args.index('-D')+1]))
        with patch.dict(os.environ,WORKER_MODE='render',WORKER_REQUEST_ID='a'*32), patch('private_worker.snapshot',return_value=job), \
             patch.object(common,'ROOT',root),patch.object(common,'load_config',return_value=cfg), \
             patch.object(common,'apply_usage_baseline'),patch.object(common,'increment_usage'), \
             patch.object(common,'gh',side_effect=fetch),patch.object(worker,'_copy_usage'), \
             patch.object(worker,'_remove_heavy_files'),patch.object(build,'increment_usage'), \
             patch.object(semantic_motion.llm,'ask_json',side_effect=AssertionError('planned twice')), \
             patch.object(art_bridge,'Bridge',return_value=bridge), \
             patch.object(long_form.yt,'upload',return_value='offline') as upload:
            worker.main()
            self.assertEqual(upload.call_count,int(kind=='long'))
        out = root/'worker-output'
        result = json.loads((out/'result.json').read_text())
        self.assertTrue(result['ok'],result.get('error'))
        self.assertEqual([row['motion'] for row in result['meta']['assets']],['spin','transfer'])
        self.assertNotIn('rear wheel',(out/'asset_manifest.json').read_text())
        self.assertEqual(session.puts,1)
        ass = (out/'subs.ass').read_text()
        self.assertIn(r'\an8',ass)
        self.assertIn(r'\an2',ass)
        self.assertNotIn(r'\i1',ass)
        self.assertIn(r'\fscy115',ass)
        source = out/('preview.mp4' if kind=='short' else 'final.mp4')
        mp4 = destination/f'{kind}-worker-motion.mp4'
        ffmpeg('-i',source,'-map','0:v:0','-c','copy',mp4)
        ffmpeg('-xerror','-i',mp4,'-f','null','-')
        probe = subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
            '-show_entries','stream=width,height,r_frame_rate,nb_read_frames','-of','json',str(mp4)])
        expected = dict(width=w,height=h,r_frame_rate='30/1',nb_read_frames='120')
        row = json.loads(probe)['streams'][0]
        self.assertEqual({key:row[key] for key in expected},expected)
        ffmpeg('-i',mp4,'-vf',"select='eq(n,16)+eq(n,43)+eq(n,84)+eq(n,119)',scale=iw/4:ih/4,tile=2x2",
               '-frames:v',1,destination/f'{kind}-worker-motion.png')
