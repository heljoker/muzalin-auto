import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_core import build
import llm
import semantic_motion


LINE = 'The rear wheel rotates.'
SCENES = [dict(narration=LINE) for _ in range(16)]
DURS = [2] * len(SCENES)
WORDS = [(word, 2*i+j*.25, 2*i+j*.25+.20)
         for i in range(len(SCENES)) for j, word in enumerate(LINE.split())]


def row(i, subject='rear wheel'):
    return dict(i=i, subject=subject, action='rotates', kind='spin')


class StoryboardBatchTests(unittest.TestCase):
    def test_short_resumes_partial_group_and_stops_calls_during_outage(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir)

            def prepare():
                return semantic_motion.serialize(SCENES, DURS, WORDS, {}, private=True,
                                                 shorts=True, checkpoint_dir=path)

            def respond(prompt, *args, **kwargs):
                if 'Repair only these indices' in prompt:
                    repairs = json.loads(prompt.split('from line, not before/after. ')[1])
                    indexes = [item['i'] for item in repairs]
                    self.assertEqual(indexes, [0, 2, 3, 4, 5, 6])
                    return dict(shots=[*(row(i) for i in indexes), row(1)])
                lines = json.loads(prompt.split('Input utterances: ')[1])
                self.assertLessEqual(len(lines), 7)
                self.assertTrue(kwargs['short_storyboard'])
                return dict(shots=[row(i) for i in range(len(lines))])

            partial = dict(row(1, 'wheel'), extra='untrusted provider data')
            with patch.object(llm, 'ask_json', side_effect=[dict(shots=[partial]), RuntimeError]) as ask:
                shots = prepare()
                self.assertEqual(ask.call_count, 2)
                self.assertEqual(len(json.loads(ask.call_args_list[0].args[0].split('Input utterances: ')[1])), 7)
                self.assertEqual(shots[1]['subject'], 'wheel')
                self.assertEqual(shots[8]['kind'], 'spin')
            saved = json.loads((path / 'group-0.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['shots'], [row(1, 'wheel')])

            with patch.object(llm, 'ask_json', side_effect=respond) as ask:
                resumed = prepare()
                self.assertEqual(ask.call_count, 3)
            with patch.object(llm, 'ask_json') as ask:
                self.assertEqual(prepare(), resumed)
                ask.assert_not_called()
            self.assertEqual(resumed[1]['subject'], 'wheel')
            self.assertEqual([beat['parent'] for beat in resumed], list(range(len(SCENES))))
            self.assertTrue(all(beat['frames'] == 2 * build.FPS for beat in resumed))

    def test_private_long_plan_keeps_its_batch_size(self):
        with patch.object(llm, 'ask_json', return_value=dict(shots=[row(i) for i in range(16)])) as ask:
            semantic_motion.prepare(SCENES, DURS, WORDS, {}, private=True)
        ask.assert_called_once()
        self.assertNotIn('short_storyboard', ask.call_args.kwargs)

    def test_only_short_storyboard_uses_pinned_direct_mode(self):
        model = llm.OPENROUTER_MODELS[0]
        provider = dict(name='openrouter', base=llm.OPENROUTER_BASE, models=[model], key='fixture')
        response = Mock(status_code=200)
        response.json.return_value = dict(choices=[dict(message=dict(content='{"shots":[]}'))])
        with patch.object(llm, 'active_providers', return_value=[provider]), \
             patch.object(llm, '_spend'), patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', return_value=response) as post:
            llm.ask_json('fixture', {}, private=True, short_storyboard=True)
            llm.ask_json('fixture', {}, private=True)
            short, long = [call.kwargs['json'] for call in post.call_args_list]
            self.assertEqual(short['model'], model)
            self.assertEqual(short['provider']['max_price'], {'prompt': 0, 'completion': 0, 'request': 0})
            self.assertEqual(short['reasoning'], {'effort': 'none'})
            self.assertEqual(short['chat_template_kwargs'], {'enable_thinking': False})
            self.assertNotIn('reasoning', long)

    def test_both_reserves_spend_entire_budget_without_text(self):
        import motion_director
        lines = ['The Home button stays still.', 'Check the pressure sensor.', 'The screen stays dark.'] * 9
        audio = dict(durs=[2]*27, words=[
            (word, i*2+j*.25, i*2+j*.25+.20)
            for i, line in enumerate(lines) for j, word in enumerate(line.split())])
        provider = dict(name='openrouter', base=llm.OPENROUTER_BASE,
                        models=llm.OPENROUTER_MODELS, key='fixture')
        response = Mock(status_code=200)
        response.json.return_value = dict(
            choices=[dict(message=dict(content=''), finish_reason='length')],
            usage=dict(completion_tokens=2400, completion_tokens_details=dict(reasoning_tokens=2400)))
        with patch.object(llm, 'active_providers', return_value=[provider]), \
             patch.object(llm, '_spend'), patch.object(llm, '_record_token_usage'), \
             patch.object(llm._session, 'post', return_value=response) as post:
            beats = motion_director.direct([dict(narration=line) for line in lines], audio, {})
        requests = [c.kwargs['json'] for c in post.call_args_list]
        self.assertEqual([body['model'] for body in requests], list(llm.OPENROUTER_MODELS))
        self.assertTrue(all(body['reasoning']['effort'] == 'none' for body in requests))
        self.assertEqual(len(beats), 27)
        self.assertFalse(motion_director.needs_review(beats))
        self.assertEqual(sum(b['frames'] for b in beats), 54*build.FPS)
