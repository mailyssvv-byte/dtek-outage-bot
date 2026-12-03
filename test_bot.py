import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch
import bot
from bot import slots, intervals

class ScheduleTests(unittest.TestCase):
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
            self.assertEqual(calls[2][1]['caption'],'Твій графік відключень оновився 🤓')

    def test_source_failure_warns_once(self):
        calls=[]
        with tempfile.TemporaryDirectory() as directory, patch.object(bot,'STATE',Path(directory)/'state.json'), \
             patch.object(bot,'load_data',side_effect=OSError()), \
             patch.object(bot,'telegram',side_effect=lambda *a: calls.append(a)), \
             patch.dict('os.environ',{'TELEGRAM_CHAT_ID':'test','TELEGRAM_BOT_TOKEN':'test-token'}):
            bot.main(); bot.main()
            self.assertEqual(len(calls),1)

    def test_transition_notifications_once(self):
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
            self.assertEqual(sum(c[1].get('text','').startswith('Світла немає') for c in calls),1)
            current[0]+=timedelta(hours=1); source['lastUpdated']=current[0].isoformat()
            bot.main(); bot.main()
            self.assertEqual(sum(c[1].get('text','').startswith('Світло є') for c in calls),1)

if __name__ == '__main__': unittest.main()
