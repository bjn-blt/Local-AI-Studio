"""Read-only bounded queue calendar queries using execution starts, never creation."""
import datetime
from pathlib import Path
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import queue_server


class Eastern2026(datetime.tzinfo):
    """Only the two 2026 US transition dates are needed for these midnight fixtures."""
    def utcoffset(self,value):
        wall=value.replace(tzinfo=None)
        daylight=datetime.datetime(2026,3,8,2)<=wall<datetime.datetime(2026,11,1,2)
        return datetime.timedelta(hours=-4 if daylight else -5)
    def dst(self,value):return self.utcoffset(value)-datetime.timedelta(hours=-5)
    def tzname(self,value):return 'EDT' if self.dst(value) else 'EST'


class QueueCalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp=temporary_directory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)
        self.patch=mock.patch.object(queue_server,'STATE',self.path)
        self.patch.start();self.addCleanup(self.patch.stop)
        self.summary=mock.patch.object(queue_server,'summary',side_effect=lambda identifier:{'id':identifier})
        self.summary.start();self.addCleanup(self.summary.stop)
        with queue_server.database() as db:
            db.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY,created TEXT,started TEXT,status TEXT)')
        self.reference=datetime.datetime(2026,10,24,12,tzinfo=datetime.timezone(datetime.timedelta(hours=8)))

    def insert(self,identifier,started,status='completed',created='2026-10-01T00:00:00+08:00'):
        with queue_server.database() as db:
            db.execute('INSERT INTO jobs VALUES (?,?,?,?)',(identifier,created,started,status))

    def page(self,query=''):return queue_server.job_page(query,self.reference)

    def test_default_retains_latest_40_but_today_counts_all_execution_starts(self):
        for number in range(63):
            self.insert(str(number),'2026-10-24T10:00:00+08:00',created=f'2026-10-{number%23+1:02}T00:00:{number%60:02}+08:00')
        self.insert('old-created-today-started','2026-10-24T11:00:00+08:00','failed')
        self.insert('queued-never-started',None,'queued','2026-10-24T11:59:00+08:00')
        value=self.page()
        self.assertEqual(len(value['jobs']),40)
        self.assertEqual(value['jobs'][0]['id'],'queued-never-started')
        self.assertEqual(value['calendar']['today'],64)
        self.assertEqual(value['calendar']['active'],1)
        self.assertEqual(value['calendar']['total'],65)
        self.assertEqual(value['calendar']['basis'],'started')

    def test_date_pages_find_history_outside_latest40_without_duplicates(self):
        for number in range(61):self.insert(f'{number:03}','2026-10-24T10:00:00+08:00')
        first=self.page('period=today&offset=0');second=self.page('period=today&offset=40')
        a={item['id'] for item in first['jobs']};b={item['id'] for item in second['jobs']}
        self.assertEqual((len(a),len(b)),(40,21));self.assertFalse(a&b)
        self.assertTrue(first['calendar']['has_more']);self.assertFalse(second['calendar']['has_more'])
        self.assertEqual(first['calendar']['matching'],61)

    def test_local_midnight_and_offsets_include_started_failed_and_interrupted(self):
        self.insert('yesterday','2026-10-23T23:59:59.999999+08:00')
        self.insert('midnight','2026-10-24T00:00:00+08:00','failed')
        self.insert('utc-same-instant','2026-10-23T16:00:00+00:00','interrupted')
        self.insert('running','2026-10-24T11:00:00+08:00','running')
        self.insert('next-day','2026-10-25T00:00:00+08:00')
        self.insert('future-created-old-start','2026-10-23T10:00:00+08:00',created='2026-10-24T13:00:00+08:00')
        self.assertEqual({item['id'] for item in self.page('period=today')['jobs']},{'midnight','utc-same-instant','running'})
        self.assertEqual({item['id'] for item in self.page('period=yesterday')['jobs']},{'yesterday','future-created-old-start'})

    def test_null_empty_and_invalid_dates_never_count_as_execution(self):
        for index,value in enumerate((None,'','not-a-date','2026-99-88T25:00:00+08:00')):self.insert(str(index),value)
        value=self.page('period=today')
        self.assertEqual(value['jobs'],[]);self.assertEqual(value['calendar']['today'],0)
        self.assertEqual(value['calendar']['yesterday'],0);self.assertEqual(value['calendar']['total'],4)

    def test_read_queries_leave_all_rows_unchanged(self):
        self.insert('one','2026-10-24T10:00:00+08:00')
        with queue_server.database() as db:before=[tuple(row) for row in db.execute('SELECT * FROM jobs')]
        self.page();self.page('period=today');self.page('period=yesterday&offset=40')
        with queue_server.database() as db:after=[tuple(row) for row in db.execute('SELECT * FROM jobs')]
        self.assertEqual(before,after)

    def test_query_validation_rejects_unbounded_or_ambiguous_requests(self):
        for query in ('period=week','period=today&period=yesterday','offset=-1','offset=1.5','offset=1000001','offset=40','period=today&limit=9999','period=','period=today&offset=00','offset=','other=yes'):
            with self.subTest(query=query),self.assertRaises(ValueError):self.page(query)

    def test_daylight_saving_midnights_are_23_and_25_hours_apart(self):
        for month,day,hours in ((3,8,23),(11,1,25)):
            reference=datetime.datetime(2026,month,day,12,tzinfo=Eastern2026())
            value=queue_server.execution_calendar(reference)
            start=datetime.datetime.fromisoformat(value['today_start'])
            end=datetime.datetime.fromisoformat(value['tomorrow_start'])
            self.assertEqual((end-start).total_seconds(),hours*3600)

    def test_unzoned_reference_rejected_instead_of_assuming_utc(self):
        with self.assertRaises(ValueError):queue_server.execution_calendar(datetime.datetime(2026,10,24))


if __name__=='__main__':unittest.main()
