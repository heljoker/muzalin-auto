import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import yaml
import test_poll_controls

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'src'))
import editorial
import pipeline


class Review(unittest.TestCase):
    def test_offline_route_and_source(self):
        cfg=yaml.safe_load((root/'config.yaml').read_text())
        topic={'kind':'news'}
        draft={'scenes':[{'narration':'20 units available now.'}]}
        source=('header\n'+json.dumps({'article_text':'The laboratory tested 10 units.'}),None)
        model=editorial.llm
        with patch.dict(os.environ,{'CLOUDFLARE_ACCOUNT_ID':'fixture','CLOUDFLARE_API_TOKEN':'fixture'}), \
                patch.object(model,'_spent',return_value=0), patch.object(model,'_spend'), \
                patch.object(model,'_record_token_usage'), patch.object(model._session,'post') as post:
            warnings=editorial.review(draft,topic,source,cfg)
            self.assertIn('20',warnings[0])
            self.assertIn('прототип',warnings[1])
            post.assert_not_called()
            cfg['editorial_free_route_confirmed']=True
            post.return_value.status_code=200
            report={'findings':[dict(line=1,status='unsupported',quote='tested 10 units')]}
            post.return_value.json.return_value={'choices':[{'message':{'content':json.dumps(report)}}]}
            warnings=editorial.review(draft,topic,source,cfg)
            self.assertIn('unsupported',warnings[-1])
            self.assertEqual(post.call_args.args[0],'https://api.cloudflare.com/client/v4/accounts/fixture/ai/v1/chat/completions')
            self.assertIn(post.call_args.kwargs['json']['model'],model.FREE_MODEL_ALLOWLIST['cloudflare'])
            report['findings'][0]['quote']='invented'
            with patch.object(model,'ask_json',return_value=report),self.assertRaises(ValueError):
                editorial.review(draft,topic,source,cfg)


class PlanAndEdit(unittest.TestCase):
    setUp=test_poll_controls.Controls.setUp
    event=test_poll_controls.Controls.event

    def test_week_boundary(self):
        monday=4*86400
        self.state['completed']=[dict(kind='short',completed_at=monday-1),
                                 dict(kind='short',completed_at=monday),
                                 dict(kind='long',completed_at=monday+1)]
        plan=self.p._plan(self.state,monday+2,True)
        self.assertIn('1970-01-05 · Shorts 1/3',plan)
        self.assertIn('Long за неделю 1/2',plan)
        self.assertEqual(plan.count('Shorts'),7)

    def test_one_scene_invalidates_old_button(self):
        self.p.pipeline=pipeline
        lines=['5 things ' + 'opening ' * 39,'Old','More ' + 'detail ' * 39,'But why?','Next','What do you own? Tell us in the comments.',
               'Like, subscribe and share with friends.']
        roles=['opening_hook','body','body','mid_hook','body','audience_question','final_cta']
        scenes=[dict(role=r,narration=t,visual_query='devices') for t,r in zip(lines,roles)]
        self.job.update(kind='short',topic={'kind':'evergreen'},draft=dict(scenes=scenes,
                        title='Title',description='Body',tags=list('abcdefgh'),keywords=list('abcde')))
        cfg={'short':{'words_min':1,'words_max':195}}
        msg={'message':{'chat':{'id':42},'from':{'id':42},'text':'/scene 2 Changed'}}
        self.p.handle(msg,cfg,self.state)
        self.p.log.assert_not_called()
        self.assertEqual(self.job['draft']['scenes'][1]['narration'],'Changed')
        self.assertEqual(scenes[1]['narration'],'Old')
        self.event('approve_script:j:2',button=True)
        self.p._start_worker.assert_not_called()
        self.event('approve_script:j:3',button=True,cid='new')
        self.p._start_worker.assert_called_once()

    def test_duplicate_command_after_serialized_restart(self):
        self.p.send_topics.blocked_topics.return_value = []
        self.state.update(current=None,queue=[])
        update={'update_id':18,'message':{'chat':{'id':42},'from':{'id':42},'text':'/short'}}
        self.p.consume_update(update,{},self.state)
        restored=json.loads(json.dumps(self.state))
        self.p.consume_update(update,{},restored)
        self.assertEqual(restored['topic_request'], self.state['topic_request'])
        self.p.send_topics.blocked_topics.assert_called_once()
        self.assertEqual(restored['tg_offset'],19)

    def test_dual_schedule_and_queue(self):
        import datetime
        import send_topics
        cfg={'schedule':{'long_weekdays':[1,5]}}
        monday=datetime.datetime(2026,12,21,4,tzinfo=datetime.timezone.utc)
        calls=[]
        with patch.object(send_topics,'offer_topics',side_effect=lambda kind,cfg,state: calls.append(kind)):
            state={}
            for day in range(7):
                now=monday+datetime.timedelta(days=day)
                state['current']={'status':'await_mix'}
                self.assertIsNone(send_topics.scheduled_kind(cfg,state,now))
                state['current']=None
                for _ in range(3):
                    kind=send_topics.scheduled_kind(cfg,state,now)
                    send_topics.run_scheduled(cfg,state,kind,now)
                    state=json.loads(json.dumps(state))
            self.assertEqual(calls.count('short'),7)
            self.assertEqual(calls.count('long'),2)
            self.assertIsNone(send_topics.scheduled_kind(cfg,{'sched_done':now.date().isoformat()},now))
