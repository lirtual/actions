"""Pinned OpenList task observations, not a live-provider acceptance test."""
import unittest
from unittest.mock import patch
from test_cloud_download import cloud, Native, Receipt, ATTEMPT, URLS

DEST = '/source/download'

class Offline(Native):
    def __init__(self, tool, observations):
        super().__init__()
        self.tool = tool
        self.tree[DEST] = None
        self.observations = iter(observations)
        self.last = None
    def storages(self):
        return [{'mount_path':'/source','driver':self.tool,'status':'work','disabled':False}]
    def call(self, route, method='GET', payload=None, query=None):
        self.calls.append((route,payload,query))
        if route == '/api/public/offline_download_tools':
            return [self.tool]
        if route == '/api/fs/add_offline_download':
            assert payload['path'] == DEST
            assert payload['delete_policy'] == 'delete_never'
            task = {'id':f'download-{len(self.downloads)+1}','state':0,'status':'','error':'',
                    'name':f'download {payload["urls"][0]} to ({DEST})'}
            self.downloads.append(task)
            return {'tasks':[task]}
        if route == '/api/task/offline_download/info':
            task = next(x for x in self.downloads if x['id']==query['tid'])
            self.last = next(self.observations, self.last)
            if isinstance(self.last, Exception):
                raise self.last
            return {**task, **self.last}
        raise AssertionError(route)

class NativeSubmissionTests(unittest.TestCase):
    def run_one(self, tool, observations):
        api = Offline(tool,observations)
        receipt = Receipt()
        with patch.object(cloud.time,'sleep'):
            cloud.run_download(api,(ATTEMPT,URLS[:1],DEST,tool),receipt)
        return api, receipt
    def test_115_zero_percent_is_accepted_without_staging(self):
        api,r = self.run_one('115 Open',[{'state':1,'status':''},
              {'state':1,'status':'[115 Open]: Ready to start offline download','progress':0}])
        self.assertEqual(r.value['status'],'succeeded')
        self.assertEqual(r.value['accepted_urls'],1)
        self.assertEqual(len(api.downloads),1)
        self.assertFalse(any(x[0] in ('/api/fs/mkdir','/api/fs/copy','/api/fs/remove') for x in api.calls))
    def test_pikpak_exact_gid_match_projection_at_zero_percent(self):
        api,r = self.run_one('PikPak',[{'state':1,'status':'[PikPak]: ','progress':0}])
        self.assertEqual(r.value['accepted_urls'],1)
        self.assertEqual(len(api.downloads),1)
    def test_mismatch_before_submit(self):
        api = Native()
        r=Receipt()
        with self.assertRaises(cloud.TransferError):
            cloud.run_download(api,(ATTEMPT,URLS,'/destination/download','PikPak'),r)
        self.assertEqual(api.downloads,[])

    def test_local_queue_missing_cloud_task_and_query_error_never_confirm(self):
        for tool, observation in (
            ('115 Open', {'state':1,'status':'','progress':0}),
            ('PikPak', {'state':1,'status':'[PikPak]: the task has been deleted'}),
            ('115 Open', cloud.TransferError('task_poll','request_unavailable','unknown')),
        ):
            with self.subTest(tool=tool,observation=observation):
                api,r=Offline(tool,[observation]),Receipt()
                with patch.object(cloud,'NATIVE_ACCEPTANCE_BUDGET',0.002), patch.object(cloud.time,'sleep'):
                    with self.assertRaises(cloud.TransferError):
                        cloud.run_download(api,(ATTEMPT,URLS[:1],DEST,tool),r)
                self.assertEqual(r.value['unknown_urls'],1)
                self.assertEqual(r.value['accepted_urls'],0)
                self.assertEqual(len(api.downloads),1)

    def test_mixed_acceptance_rejection_does_not_report_success(self):
        api=Offline('115 Open',[
            {'state':1,'status':'[115 Open]: Ready to start offline download'},
            {'state':4,'status':'[115 Open]: Offline download failed','error':'failed'},
        ])
        r=Receipt()
        with self.assertRaises(cloud.TransferError):
            cloud.run_download(api,(ATTEMPT,URLS,DEST,'115 Open'),r)
        self.assertEqual(r.value['outcome'],'partial')
        self.assertEqual((r.value['accepted_urls'],r.value['rejected_urls']),(1,1))

    def test_lost_submission_not_replayed(self):
        api=Offline('115 Open',[])
        call=api.call
        def lost(route,method='GET',payload=None,query=None):
            result=call(route,method,payload,query)
            if route=='/api/fs/add_offline_download':
                raise cloud.TransferError('openlist_api','request_unavailable','unknown')
            return result
        api.call=lost
        r=Receipt()
        with self.assertRaises(cloud.TransferError):
            cloud.run_download(api,(ATTEMPT,[URLS[0],URLS[0]],DEST,'115 Open'),r)
        self.assertEqual(len(api.downloads),1)
        self.assertEqual(r.value['unknown_urls'],2)
