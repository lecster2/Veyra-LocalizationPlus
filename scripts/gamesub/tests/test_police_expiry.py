"""Police facts age on the capture timeline, independently of card visibility."""
import unittest
from unittest.mock import patch

from gamesub.config import Config
from gamesub.live import Display
from gamesub.multi import MultiEngine
from gamesub.police_metadata import PoliceState
from gamesub.veyra_worker import _Stream


def report(at, **updates):
    return dict(confirmed=True, occurrence=at, updatedAt=at, updates=updates)


def effect(target, **values):
    return dict(target=target, operation='set', values=values,
                qualifiers=dict(time_scope='current', certainty='asserted'))


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        self.state = PoliceState()

    def apply(self, at, **updates):
        self.state.apply(report(at, **updates))
        return self.state.snapshot()

    def test_single_library_display_expires_during_silence(self):
        display = Display()
        display.police_state = self.state
        self.apply(10, location=dict(place='旧地点'))
        self.assertIn('location', display.snapshot(129)['police_status'])
        self.assertIsNone(display.snapshot(130)['police_status'])
        self.assertIsNone(display.snapshot(131)['police_reset'])

    def test_ignored_effect_cannot_extend_pursuit(self):
        self.apply(0, visual=dict(state='visual'))
        self.apply(95, _ui_effects=[effect('visual', state='reported')])
        self.assertEqual(self.state.expire(120), 'idle_timeout')

    def test_twenty_minute_gap_without_intermediate_poll(self):
        self.apply(10, mobility=dict(mode='car', vehicleClass='轿车', colorKey='red'))
        fresh = self.apply(1210, visual=dict(state='visual'))
        self.assertNotIn('mobility', fresh)
        self.assertFalse(fresh['wantedStyle']['traitsKnown'])
        self.assertEqual(fresh['action']['state'], 'pursuit')

    def test_expiry_tick_is_published_once_and_old_lane_cannot_repopulate(self):
        engine = MultiEngine([], priority_verify=False)
        self.addCleanup(engine.close)
        stream = _Stream(Config(), stack_police=True)
        stream.epoch = 7
        old = report(10, location=dict(place='旧地点'))
        engine.police.apply(old)
        with patch('gamesub.veyra_worker._write') as write:
            stream.publish(engine, 10_000_000)
            engine.police.apply(dict(old, updatedAt=80))
            engine.police.apply(report(90))
            engine.police.apply(report(100, _ui_effects=[]))
            engine.police.apply(dict(report(110, visual=dict(state='lost')), confirmed=False))
            stream.publish(engine, 129_999_999)
            self.assertIn('location', engine.police.status)
            stream.publish(engine, 130_000_000)
            self.assertIsNone(engine.police.snapshot())
            self.assertFalse(engine.police._history)
            self.assertFalse(engine.police.tokens)
            engine.police.apply(old)
            engine.police.apply(dict(old, occurrence=89, startedAt=9, updatedAt=131))
            engine.police.apply(report(129, location=dict(place='迟到')))
            stream.publish(engine, 131_000_000)
            self.assertIsNone(engine.police.snapshot())
            engine.police.apply(report(130, mobility=dict(mode='foot')))
            stream.publish(engine, 132_000_000)
        events = [c.kwargs for c in write.call_args_list if c.args == ('police',)]
        self.assertEqual([e['reason'] for e in events if e['status'] is None], ['idle_timeout'])
        self.assertEqual(events[-1]['status']['mobility']['mode'], 'foot')
        self.assertNotIn('location', events[-1]['status'])

    def test_active_pursuit_drops_each_detail_on_deadline_without_waking_hud(self):
        self.apply(0, wantedPhase=dict(state='heat'), location=dict(place='旧地点'),
                   mobility=dict(mode='car', model='旧车'),
                   clothing=dict(subjectId='suspect_a', parts=dict(top=dict(type='外套'))))
        self.apply(100, threat=dict(label='持械'))
        self.state.expire(119.99)
        self.assertIn('displayLocation', self.state.status)
        self.state.expire(120)
        for key in ('location', 'displayLocation', 'knownLocation'):
            self.assertNotIn(key, self.state.status)
        self.state.expire(179.99)
        self.assertIn('mobility', self.state.status)
        self.state.expire(180)
        self.assertNotIn('mobility', self.state.status)
        self.apply(200, threat=dict(label='持械'))
        self.state.expire(299.99)
        self.assertEqual(self.state.status['wantedStyle']['state'], 'heat_known')
        self.state.expire(300)
        self.assertNotIn('clothing', self.state.status)
        self.assertEqual(self.state.status['wantedStyle'], dict(state='heat_unknown', traitsKnown=False, updatedAt=0))
        self.assertEqual(self.state.status['action']['updatedAt'], 0)
        self.assertEqual(self.state.expire(320), 'idle_timeout')

    def test_late_channel_replay_does_not_revive_expired_location_or_car(self):
        self.apply(1, location=dict(place='旧地点'), mobility=dict(mode='car', model='旧车'))
        self.apply(100, threat=dict(label='持械'))
        self.state.expire(190)
        status = self.apply(80, appearance=dict(description='短发'))
        self.assertNotIn('mobility', status)
        self.assertNotIn('displayLocation', status)
        self.assertEqual(status['appearance']['description'], '短发')

    def test_rolled_history_cannot_restore_expired_details_or_survive_idle_reset(self):
        self.apply(1, location=dict(place='旧地点'), mobility=dict(mode='car', model='旧车'))
        for at in range(2, 200):
            self.apply(at, threat=dict(label='持械'))
        self.assertIn('location', self.state._checkpoint)
        status = self.apply(170.5, appearance=dict(description='短发'))
        self.assertNotIn('location', status)
        self.assertNotIn('mobility', status)
        self.assertEqual(status['appearance']['description'], '短发')
        self.assertEqual(self.state.expire(319), 'idle_timeout')
        self.assertFalse(self.state._checkpoint)
        self.assertIsNone(self.apply(198.5, location=dict(place='迟到')))

    def test_newer_model_and_garments_survive_older_colour_and_part(self):
        self.apply(0, mobility=dict(mode='car', colorKey='red', colorLabel='红色'),
                   clothing=dict(subjectId='suspect_a', parts=dict(
                       top=dict(type='外套', typeKey='coat', colorKey='red', colorLabel='红色'),
                       bottom=dict(type='短裤'))))
        self.apply(100, mobility=dict(mode='car', model='新型号'),
                   clothing=dict(subjectId='suspect_a', parts=dict(top=dict(type='外套', typeKey='coat'))))
        self.state.expire(180)
        vehicle = self.state.status['mobility']
        self.assertEqual(vehicle['description'], '新型号')
        self.assertEqual(vehicle['updatedAt'], 100)
        self.assertNotIn('colorKey', vehicle)
        self.apply(200, threat=dict(label='持械'))
        self.state.expire(300)
        parts = self.state.status['clothing'][0]['parts']
        self.assertEqual(list(parts), ['top'])
        self.assertEqual(parts['top']['description'], '外套')
        self.assertNotIn('colorKey', parts['top'])

    def test_reviewed_attributes_and_generic_knowledge_expire_individually(self):
        self.apply(0, _ui_effects=[effect('appearance', subjectId='suspect_a', description='短发'),
                                  effect('appearance', subjectId='suspect_b', known=True)])
        self.apply(100, _ui_effects=[effect('appearance', subjectId='suspect_a',
                                           attribute='height', description='高个子')])
        self.apply(200, threat=dict(label='持械'))
        self.state.expire(300)
        people = self.state.snapshot()['appearances']
        self.assertEqual([p['description'] for p in people], ['高个子'])
        self.apply(305, wantedPhase=dict(state='heat'))
        self.state.expire(400)
        self.assertFalse(self.state.snapshot().get('appearances'))
        self.assertFalse(self.state.status['wantedStyle']['traitsKnown'])
