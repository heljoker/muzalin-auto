import unittest
import test_poll_controls


class Decisions(unittest.TestCase):
    setUp = test_poll_controls.Controls.setUp
    event = test_poll_controls.Controls.event
    def test_voice_only_is_not_publication(self):
        self.job.update(kind='short', status='await_ready', video_id='v')
        self.event('publish:j', button=True)
        self.p.yt.publish.assert_not_called()
        self.event('voice_only:j:wrong', button=True, cid='b')
        self.assertNotIn('voice_only_for', self.job)
        self.event('voice_only:j:v', button=True, cid='c')
        self.assertEqual(self.job['voice_only_for'], 'v')
        self.p.yt.publish.assert_not_called()
        self.event('publish:j', button=True, cid='stale')
        self.p.yt.publish.assert_not_called()
        self.event('voice_only:j:v', button=True, cid='c2')
        self.p.yt.publish.assert_not_called()
        self.job['video_id'] = 'another'
        self.event('publish:j', button=True, cid='d')
        self.p.yt.publish.assert_not_called()

    def test_views_are_read_only(self):
        self.job['topic'] = {'title': 'Fixture'}
        for command in ['/queue', '/day', '/week', '/history']:
            self.event(command)
            self.assertIn('used' if command == '/history' else 'Fixture', self.p.tg.send.call_args.args[0])
        self.p.save_state.assert_not_called()
