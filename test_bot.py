import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch
import bot
from bot import slots, intervals

class ScheduleTests(unittest.TestCase):
    def test_direct_source_parses_schedule_and_rejects_protection_page(self):
        now=datetime(2026,12,3,6,40,tzinfo=bot.TZ)
        hours={str(i): 'yes' for i in range(1,25)}
        fact={'data':{str(int(now.replace(hour=0,minute=0).timestamp())):{'GPV2.1':hours}},'update':'03.12.2026 06:35'}
        data=bot.parse_direct_page('DisconSchedule.fact = '+json.dumps(fact)+';',now)
        self.assertEqual(data['fact'],fact)
        with self.assertRaises(ValueError): bot.parse_direct_page('<html>blocked</html>',now)

    def test_half_hours_and_intervals(self):
        hours={str(i): 'yes' for i in range(1,25)}
        hours.update({'1':'no','2':'first','3':'second','24':'no'})
        values=slots(hours)
        self.assertEqual(intervals(values,'off'),['00:00–01:30','02:30–03:00','23:00–24:00'])
        self.assertEqual(len(values),48)
    def test_unknown_and_incomplete_fail_closed(self):
        with self.assertRaises(ValueError): slots({'1':'yes'})
        hours={str(i): 'yes' for i in range(1,25)}; hours['1']='unknown'
        with self.assertRaises(ValueError): slots(hours)
    def test_possible_is_distinct(self):
        hours={str(i): 'yes' for i in range(1,25)}; hours['1']='mfirst'
        self.assertEqual(slots(hours)[:2],['maybe','on'])

    def test_changes(self):
        def schedule(*pairs):
            result=['on']*48
            for a,b in pairs: result[a:b]=['off']*(b-a)
            return result
        cases=[(schedule((32,36)),schedule((32,38)),'подовжили'),
               (schedule((32,38)),schedule((32,36)),'скоротили'),
               (schedule((32,36)),schedule((34,38)),'Час відключення змінили'),
               (schedule(),schedule((32,36)),'Додали'),
               (schedule((32,36)),schedule(),'Скасували')]
        for old,new,label in cases:
            with self.subTest(label=label): self.assertIn(label,bot.schedule_changes(old,new))
        old=schedule((32,36)); new=old.copy(); new[33]='maybe'
        self.assertIn('можливими',bot.schedule_changes(old,new))

class WorkflowTests(unittest.TestCase):
    def test_first_run_change_and_warning_deduplication(self):
        now=datetime(2026,12,3,6,40,tzinfo=bot.TZ)
        hours={str(i): 'yes' for i in range(1,25)}; hours['8']='no'
        source={'regionId':'kyiv-region','lastUpdated':now.isoformat(),
                'lastUpdateStatus':{'ok':True},'fact':{'update':'03.12.2026 06:40',
                'data':{str(int(now.replace(hour=0,minute=0).timestamp())):{'GPV2.1':hours}}}}
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return now
        calls=[]
        with tempfile.TemporaryDirectory() as directory, patch.object(bot,'STATE',Path(directory)/'state.json'), \
             patch.object(bot,'datetime',Clock), patch.object(bot,'load_data',return_value=source), \
             patch.object(bot,'render',return_value=None), patch.object(bot,'telegram',side_effect=lambda *a: calls.append(a)), \
             patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'test','TELEGRAM_BOT_TOKEN':'test-token'}):
            bot.main(); bot.main()
            self.assertEqual([c[0] for c in calls],['sendPhoto','sendMessage'])
            self.assertEqual(calls[0][1]['caption'],'Привіт, селяни! 🙋🏼‍♂️\nОсь ваш графік відключень на 03.12.2026 💡')
            hours['9']='no'; bot.main()
            self.assertEqual([c[0] for c in calls],['sendPhoto','sendMessage','sendPhoto'])
            self.assertIn('Відключення подовжили: було 07:00–08:00, стало 07:00–09:00',calls[2][1]['caption'])

    def test_source_failure_is_silent(self):
        calls=[]
        with tempfile.TemporaryDirectory() as directory, patch.object(bot,'STATE',Path(directory)/'state.json'), \
             patch.object(bot,'load_data',side_effect=OSError()), \
             patch.object(bot,'telegram',side_effect=lambda *a: calls.append(a)), \
             patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'test','TELEGRAM_BOT_TOKEN':'test-token'}):
            bot.main(); bot.main()
            self.assertEqual(len(calls),0)

    def test_planned_transitions_do_not_send_messages(self):
        current=[datetime(2026,12,3,7,2,tzinfo=bot.TZ)]
        hours={str(i): 'yes' for i in range(1,25)}; hours['8']='no'
        source={'regionId':'kyiv-region','lastUpdated':current[0].isoformat(), 'lastUpdateStatus':{'ok':True},
                'fact':{'update':'03.12.2026 07:00','data':{str(int(current[0].replace(hour=0,minute=0).timestamp())):{'GPV2.1':hours}}}}
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return current[0]
        calls=[]
        with tempfile.TemporaryDirectory() as directory, patch.object(bot,'STATE',Path(directory)/'state.json'), \
             patch.object(bot,'datetime',Clock), patch.object(bot,'load_data',return_value=source), \
             patch.object(bot,'render',return_value=None), patch.object(bot,'telegram',side_effect=lambda *a: calls.append(a)), \
             patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'test','TELEGRAM_BOT_TOKEN':'test-token'}):
            bot.main(); bot.main()
            self.assertEqual(sum(c[1].get('text','').startswith('Світла немає') for c in calls),0)
            current[0]+=timedelta(hours=1); source['lastUpdated']=current[0].isoformat()
            bot.main(); bot.main()
            self.assertEqual(sum(c[1].get('text','').startswith('Світло є') for c in calls),0)

if __name__ == '__main__': unittest.main()
