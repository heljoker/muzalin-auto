from concurrent.futures import Future
from unittest import TestCase
from unittest.mock import patch, Mock

from test_art_bridge import MemoryGitHub, CFG
from test_core import poll, pipeline
import art_bridge as art
import codex_smart as smart


def draft():
    lines = ['One device', 'Here', 'Now', 'Why', 'Because', 'Last',
             'Which one? Tell us in the comments', 'Like subscribe and share with friends']
    roles = ['opening_hook','body','body','mid_hook','body','body','audience_question','final_cta']
    return dict(title='Device', description='A new design', tags=list('abcdefgh'), keywords=list('abcde'),
                scenes=[dict(role=r,narration=t+(' example'*24 if i<6 else ''),visual_query='camera')
                        for i,(r,t) in enumerate(zip(roles,lines))])


def record(route, actor='Codex', **kwargs):
    return dict(actor=actor, route=route, model=route['requested'], approved=True, **kwargs)


class SmartProduction(TestCase):
    def setUp(self):
        self.session = MemoryGitHub()
        self.bridge = art.Bridge(CFG,session=self.session,token='fixture')
        self.cfg = dict(CFG, codex_smart=True, short=dict(words_min=155,words_max=195))
        self.job = dict(id='test',kind='short',script_revision=1,topic=dict(title='Device'), draft=draft())

    def test_write_edit_and_reject_stale_or_unsupported(self):
        for mode in ('edit','write'):
            if mode == 'write':
                self.job.pop('draft')
                self.job = pipeline.retry_draft(self.job, self.cfg, Mock(side_effect=RuntimeError('empty')))
            req = smart.request(self.job)
            self.assertEqual(req['route']['stage'],mode)
            key = art.digest(req)
            for _ in range(2):
                self.assertIsNone(smart.exchange(self.bridge, req, self.cfg))
            self.assertEqual(self.session.puts, 1 if mode=='edit' else 2)
            answer = record(req['route'],'ChatGPT',request_digest=key,fact_checked=True,draft=draft(),
                            evidence=[dict(claim='A documented example',url='https://example.org/doc')])
            for bad in (dict(approved=False),dict(request_digest='stale'),dict(fact_checked=False),
                        dict(evidence=[]),dict(model='wrong'),dict(draft=dict(draft(),scenes=[]))):
                with self.assertRaises(ValueError):
                    smart.validate(req, dict(answer,**bad),self.cfg)
            self.session.files['/contents/editor/'+key+'/review.json',None] = art.canonical(answer)
            result = smart.exchange(self.bridge,req,self.cfg)
            job = dict(self.job,**result)
            self.assertTrue(smart.reviewed(job))
            job['draft']['title']='changed'
            self.assertFalse(smart.reviewed(job))

    def test_stop_and_late_result(self):
        poll._queue_editor(self.job)
        key = self.job['editor_key']
        self.bridge.cancel(art.cancellation('test',key))
        self.assertIsNone(smart.exchange(self.bridge,smart.request(self.job),self.cfg))
        f = Future()
        f.set_result(dict(draft=draft()))
        with patch.object(poll,'_send_script') as send:
            poll._tick_editor(self.cfg,dict(control=dict(stopped=True),current=self.job),(key,f,0),Mock())
            send.assert_not_called()

    def test_review_approval_requires_durable_commit(self):
        poll._queue_editor(self.job)
        f = Future()
        f.set_result(dict(draft=draft()))
        state = dict(current=self.job)
        task = self.job['editor_key'], f, 0
        with patch.object(poll,'_send_script') as send, patch.object(poll,'save_state'), \
             patch.object(poll.common,'persist',side_effect=[False, True]):
            poll._tick_editor(self.cfg,state,task,Mock())
            self.assertEqual(self.job['status'],'await_editor')
            send.assert_not_called()
            poll._tick_editor(self.cfg,state,task,Mock())
            send.assert_called_once()
            self.assertEqual(self.job['status'],'await_script_approval')

    def test_director_and_visual_controls_in_both_formats(self):
        for kind in ('short','long'):
            routes = {k:smart.route(k,kind) for k in ('motion','layers','quality')}
            binding = dict(smart=routes,job_id='job',draft_id='d'*64,voice_run_id=5,motion_version=4)
            beat=dict(kind='spin',frames=60,fps=30,cue=0.,duration=2.)
            ref=self.bridge.directed(binding,lambda:[beat])
            self.assertTrue(ref['motion_review'])
            self.assertIsNone(self.bridge.request(ref['key']))
            path='/contents/motion/'+ref['key']+'/direction.json'
            for actor in ('Dot','Codex'):
                answer=record(routes['motion'],actor,plan_digest=ref['digest'],edits=[])
                self.session.files[path,None]=art.canonical(answer)
                if actor=='Dot':
                    with self.assertRaises(ValueError):
                        self.bridge.status(ref)
            order,_=self.bridge.status(ref)
            receipt=dict(request_digest=order['digest'],catalog_sha256='e'*64)
            target='/contents/queue/'+order['key']+'/receipt.json'
            result=dict(receipt,approved=True,commit='d'*40)
            self.session.files[target,None]=art.canonical(result)
            with self.assertRaises(ValueError):
                self.bridge.status(order)
            for k in ('layers','quality'):
                result[k]=record(routes[k],**receipt)
            result['quality']['checks']=dict(geometry=True,captions=True,motion=True,consistency=True)
            self.session.files[target,None]=art.canonical(result)
            self.assertEqual(self.bridge.status(order)[1]['commit'],'d'*40)

    def test_worker_stages_do_not_accept_changed_reviews(self):
        self.assertEqual(smart.worker_plan(self.job,'draft',self.cfg)['profile'],'routine')
        with self.assertRaises(ValueError):
            smart.worker_plan(self.job,'voice',self.cfg)
        self.job['editor_receipt']=dict(revision=1,draft=art.digest(self.job['draft']))
        self.assertEqual(smart.worker_plan(self.job,'voice',self.cfg)['stage'],'voice')
        with self.assertRaises(ValueError):
            smart.worker_plan(self.job,'render',self.cfg)
        self.job.update(art_request=dict(motion_version=4),
                        art_receipt={role:record(smart.route(role,'short')) for role in ('layers','quality')})
        self.assertEqual(smart.worker_plan(self.job,'render',self.cfg)['stage'],'render')
        self.job.update(mix_run=51)
        self.assertEqual(smart.worker_plan(self.job,'render',self.cfg)['stage'],'mix')
        self.job['draft']['title']='changed'
        with self.assertRaises(ValueError):
            smart.worker_plan(self.job,'render',self.cfg)

    def test_invalid_answer_has_one_repair_notice(self):
        req=smart.request(self.job)
        key=art.digest(req)
        self.session.files['/contents/editor/'+key+'/review.json',None]=art.canonical({})
        for _ in range(2):
            with self.assertRaises(ValueError):
                smart.exchange(self.bridge,req,self.cfg)
        self.assertEqual(self.session.puts,2)

    def test_long_form_uses_same_fact_gate(self):
        self.job.update(kind='long')
        req=smart.request(self.job)
        chapters=[]
        for i in range(6):
            paragraphs=[]
            for j in range(3):
                role={(0,0):'opening_hook',(3,0):'mid_hook',(5,1):'audience_question',(5,2):'final_cta'}.get((i,j),'body')
                content={'audience_question':'What? Tell us in the comments.',
                         'final_cta':'Like subscribe and share with friends.'}.get(role,'Example')
                paragraphs.append(dict(role=role,narration=f'1 fact {i} {j} {content} '+' detail'*60,visual_query='chip'))
            chapters.append(dict(title=str(i),paragraphs=paragraphs))
        data=draft()
        data.pop('scenes')
        data['chapters']=chapters
        answer=record(req['route'],'ChatGPT',request_digest=art.digest(req),fact_checked=True,draft=data,
                      evidence=[dict(claim='A documented example',url='https://example.org/doc')])
        self.assertEqual(smart.validate(req,answer,self.cfg)['chapters'],chapters)
        chapters[3]['paragraphs'][0]['role']='body'
        with self.assertRaises(ValueError):
            smart.validate(req,answer,self.cfg)
