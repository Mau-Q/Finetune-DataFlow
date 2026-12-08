from concurrent.futures import ThreadPoolExecutor
import copy
import pytest
from app.services.data_library import DataLibrary, LibraryError
from app.services.data_reviews import DataReviews, revision
from app.services.training_lifecycle import TrainingLifecycle
from app.schemas.data_library import DraftCreate

ROLES=['develop','review']


@pytest.fixture
def setup(tmp_path):
    lib=DataLibrary(tmp_path/'data/library');draft=lib.create_draft(DraftCreate(name='review',modality='text',training_type='sft'))
    lib.import_rows(draft['id'],'a.jsonl',b'{"instruction":"Q1","output":"A1"}\n{"instruction":"Q2","output":"A2"}\n{"instruction":"Q3","output":"A3"}\n',{})
    service=DataReviews(lib);body={'source':draft['id'],'reviewers':['r1','r2'],'count':2,'seed':42,'request_id':'create'}
    batch=service.create(body,'dev')
    return lib,service,body,batch


def decision(item,**extras):
    return dict(version=item['version'],request_id='decision',scores={'correctness':5,'support':5,'usability':5},conclusion='pass',**extras)


def test_create_looks_up_shared_task_once(setup, tmp_path):
    lib,_,body,_=setup
    source=tmp_path/'input.jsonl';source.write_text('{"text":"source"}\n')
    from app.services.data_library import _hash
    class Tasks:
        calls=0
        def get(self, task_id):
            self.calls+=1
            return {'pipeline_config':{'execution_options':{'input_snapshot':{'path':str(source),'sha256':_hash(source.read_bytes())}}}}
    tasks=Tasks()
    with lib._writing():
        draft=lib._get('drafts',body['source'])
        draft['sample_sources']={sid:[{'task_id':'same-task'}] for sid in draft['sample_ids']}
        lib.db.put('drafts',draft)
    service=DataReviews(lib,tasks)
    batch=service.create(dict(body,count=3,request_id='cached'),'dev')
    assert tasks.calls==1
    assert all(len(item['context'])==1 for item in service.detail(batch['id'],'dev',['develop'])['items'])


def test_bulk_claim_is_atomic_and_respects_permissions(setup):
    _,service,_,batch=setup
    bid=batch['id']
    with pytest.raises(LibraryError):service.claim_many(bid,1,'outsider',['review'])
    with pytest.raises(LibraryError):service.claim_many(bid,0,'r1',['review'])
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda user: service.claim_many(bid,2,user,['review']),['r1','r2']))
    claimed=[iid for result in results for iid in result['claimed']]
    assert len(claimed)==len(set(claimed))==2
    items=service.detail(bid,'dev',['develop'])['items']
    assert all(i['status']=='claimed' and i['owner'] in ('r1','r2') for i in items)
    assert service.claim_many(bid,2,'r1',['review'])['count']==0


def test_frozen_reproducible_members_and_atomic_claim(setup):
    lib,s,body,b=setup
    assert s.create(body,'dev')['id']==b['id']
    b2=s.create(dict(body,request_id='new'),'dev')
    items=s.detail(b['id'],'r1',['review'])['items']
    assert [i['sample_id'] for i in items]==[i['sample_id'] for i in s.detail(b2['id'],'r1',['review'])['items']]
    i=items[0];original=copy.deepcopy(i['row'])
    TrainingLifecycle(lib).edit(body['source'],i['sample_id'],{'instruction':'changed','output':'new'})
    assert s.detail(b['id'],'r1',['review'])['items'][0]['row']==original
    def claim(user):
        try:return s.action(b['id'],i['id'],'claim',{'version':1},user,['review'])['owner']
        except LibraryError as e:return e.status
    with ThreadPoolExecutor(2) as pool:r=list(pool.map(claim,['r1','r2']))
    assert r.count(409)==1
    owner=next(x for x in r if x!=409);claimed=s.detail(b['id'],owner,['review'])['items'][0]
    s.action(b['id'],i['id'],'release',{'version':claimed['version'],'reason':'reassign'},'dev',['develop'])
    with pytest.raises(LibraryError):s.action(b['id'],i['id'],'submit',decision(claimed),owner,['review'])


def test_delete_unreviewed_batch_removes_items_and_context(setup):
    _,service,_,batch=setup
    bid=batch['id']
    item=service.detail(bid,'r1',['review'])['items'][0]
    item=service.action(bid,item['id'],'claim',{'version':item['version']},'r1',['review'])
    service.action(bid,item['id'],'release',{'version':item['version'],'reason':'本人释放'},'r1',['review'])
    with pytest.raises(LibraryError) as forbidden:
        service.delete(bid,'r1',['review'],batch['version'])
    assert forbidden.value.status==403
    with pytest.raises(LibraryError) as stale:
        service.delete(bid,'dev',['develop'],batch['version']+1)
    assert stale.value.status==409
    assert service.delete(bid,'dev',['develop'],batch['version'])=={'deleted':bid}
    with service.db.reading() as c:
        assert not c.execute('SELECT 1 FROM review_items WHERE batch=?',(bid,)).fetchone()
        assert not c.execute('SELECT 1 FROM review_context WHERE batch=?',(bid,)).fetchone()
    assert not service.list('dev',['develop'])


def test_delete_preserves_submitted_reviews_and_exports(setup):
    _,service,body,batch=setup
    item=service.detail(batch['id'],'r1',['review'])['items'][0]
    item=service.action(batch['id'],item['id'],'claim',{'version':item['version']},'r1',['review'])
    service.action(batch['id'],item['id'],'submit',decision(item),'r1',['review'])
    with pytest.raises(LibraryError) as reviewed:
        service.delete(batch['id'],'dev',['develop'],batch['version'])
    assert reviewed.value.status==409
    detail = service.detail(batch['id'], 'dev', ['develop'])
    assert detail['summary']['submitted'] == 1
    [listed] = service.list('r1', ['review'])
    assert listed['summary'] == detail['summary']
    assert 'items' not in listed
    assert service.list('unassigned', ['review']) == []
    submitted = detail['items'][0]
    service.action(batch['id'],submitted['id'],'reopen',{'version':submitted['version'],'reason':'重新核对'},'dev',['develop'])
    with pytest.raises(LibraryError):
        service.delete(batch['id'],'dev',['develop'],batch['version'])
    other=service.create(dict(body,request_id='exported'),'dev')
    with service.db.transaction() as c:
        c.execute('INSERT INTO data_exports VALUES(?,?,?)',('export_fixture','fixture',service.db.encode({'batch':other['id']})))
    with pytest.raises(LibraryError) as exported:
        service.delete(other['id'],'dev',['develop'],other['version'])
    assert exported.value.status==409



def test_delete_closed_reviewed_batches_while_backup_holds_dataset_lock(setup):
    from app.services.dataset_persistence import dataset_lock

    lib, service, body, first = setup
    second = service.create(dict(body, request_id='second-delete'), 'dev')
    closed = []
    for batch in (first, second):
        [iid] = service.claim_many(batch['id'], 1, 'r1', ['review'])['claimed']
        item = next(i for i in service.detail(batch['id'], 'r1', ['review'])['items'] if i['id']==iid)
        service.action(batch['id'], iid, 'submit', decision(item), 'r1', ['review'])
        with pytest.raises(LibraryError):
            service.delete(batch['id'],'dev',['develop'],batch['version'],discard_decisions=True)
        closed.append(service.close(batch['id'], 'dev', ['develop'], batch['version']))
    with pytest.raises(LibraryError):
        service.delete(closed[0]['id'],'dev',['develop'],closed[0]['version'])

    with ThreadPoolExecutor(max_workers=1) as executor:
        with dataset_lock(lib.root.parent):
            for batch in closed:
                result = executor.submit(
                    service.delete, batch['id'], 'dev', ['develop'], batch['version'], discard_decisions=True
                )
                assert result.result(timeout=3) == {'deleted': batch['id']}
    assert not service.list('dev', ['develop'])

def test_revision_conflict_validation_idempotency_and_history(setup):
    lib,s,body,b=setup;i=s.detail(b['id'],'r1',['review'])['items'][0]
    i=s.action(b['id'],i['id'],'claim',{'version':1},'r1',['review'])
    i=s.action(b['id'],i['id'],'save',{'version':i['version'],'draft':{'comment':'later'},'skipped':True},'r1',['review'])
    assert s.detail(b['id'],'r1',['review'])['summary']['submitted']==0
    invalid=decision(i);invalid['scores']['correctness']={'unknown':'缺少来源'}
    with pytest.raises(LibraryError):s.action(b['id'],i['id'],'submit',invalid,'r1',['review'])
    release=TrainingLifecycle(lib).publish(body['source']);before=TrainingLifecycle(lib).download(release['id'],'jsonl').read_bytes()
    new={'instruction':'Q1 edited','output':'A edited'}
    submitted=s.action(b['id'],i['id'],'revise',decision(i,row=new,reason='修正回答'),'r1',['review'])
    assert submitted['revision']==revision(new) and submitted['original_row']!=new
    assert s.current_status(body['source'],'dev',['develop'])['batches'][0]['passed']==1
    assert s.action(b['id'],i['id'],'revise',decision(i,row=new,reason='修正回答'),'r1',['review'])==submitted
    assert TrainingLifecycle(lib).download(release['id'],'jsonl').read_bytes()==before
    derived=s.derive(b['id'],'dev',['develop']);assert derived['rows']==[new]
    assert s.current_status(derived['id'],'dev',['develop'])['batches'][0]['passed']==1
    TrainingLifecycle(lib).edit(body['source'],i['sample_id'],{'instruction':'concurrent','output':'new'})
    assert s.current_status(body['source'],'dev',['develop'])['batches'][0]['passed']==0
    assert s.current_status(body['source'],'dev',['develop'])['batches'][0]['stale']==1
    s.action(b['id'],i['id'],'reopen',{'version':submitted['version'],'reason':'重新核对'},'dev',['develop'])
    i=s.detail(b['id'],'r1',['review'])['items'][0];i=s.action(b['id'],i['id'],'claim',{'version':i['version']},'r1',['review'])
    with pytest.raises(LibraryError):s.action(b['id'],i['id'],'revise',decision(i,row=new,reason='must conflict'),'r1',['review'])
    current=s.detail(b['id'],'r1',['review'])['items'][0]
    assert current['status']=='claimed' and len(current['history'])==1


@pytest.mark.parametrize('overrides',[
    {'conclusion':'needs_changes','comment':''},
    {'conclusion':'reject','comment':''},
    {'conclusion':'pass','tags':['其他'],'comment':''},
    {'scores':{'correctness':0,'support':5,'usability':5}},
    {'scores':{'correctness':True,'support':5,'usability':5}},
])
def test_decision_validation_preserves_claim(setup,overrides):
    lib,s,body,b=setup;i=s.detail(b['id'],'r1',['review'])['items'][0];i=s.action(b['id'],i['id'],'claim',{'version':1},'r1',['review'])
    payload=decision(i);payload.update(overrides)
    with pytest.raises(LibraryError):s.action(b['id'],i['id'],'submit',payload,'r1',['review'])
    assert s.detail(b['id'],'r1',['review'])['items'][0]['version']==i['version']

def test_assigned_batch_scopes_access_and_preserves_drafts_on_reassignment(setup):
    _, service, body, _ = setup
    batch = service.create(dict(body, request_id='assigned', assignment_mode='assigned', reviewers=[]), 'dev')
    bid = batch['id']
    manager = ['develop']
    reviewer = ['review']
    plan = {'version': 1, 'allocations': [{'reviewer': 'r1', 'count': 1}, {'reviewer': 'r2', 'count': 1}]}
    assert service.detail(bid, 'dev', manager)['assignment']['unassigned'] == 2
    with pytest.raises(LibraryError) as denied:
        service.assign(bid, plan, 'r1', reviewer)
    assert denied.value.status == 403
    with pytest.raises(LibraryError) as overallocated:
        service.assign(bid, dict(plan, allocations=[{'reviewer': 'r1', 'count': 3}]), 'dev', manager)
    assert overallocated.value.status == 409
    assert service.assign(bid, plan, 'dev', manager) == {'assigned': 2}
    with pytest.raises(LibraryError) as repeated:
        service.assign(bid, plan, 'dev', manager)
    assert repeated.value.status == 409

    r1_view = service.detail(bid, 'r1', reviewer)
    assert 'assignment' not in r1_view
    [first] = r1_view['items']
    [second] = service.detail(bid, 'r2', reviewer)['items']
    assert first['id'] != second['id']
    with pytest.raises(LibraryError) as denied:
        service.action(bid, second['id'], 'save', {'version': second['version']}, 'r1', reviewer)
    assert denied.value.status == 404
    with pytest.raises(LibraryError):
        service.claim_many(bid, 1, 'r1', reviewer)
    saved = service.action(bid, first['id'], 'save', {
        'version': first['version'], 'draft': {'comment': 'previous evaluator draft'}
    }, 'r1', reviewer)
    service.assign(bid, {
        'version': saved['version'], 'item_id': first['id'], 'reviewer': 'r2', 'reason': '换班'
    }, 'dev', manager)
    assert all(row['id'] != bid for row in service.list('r1', reviewer))
    with pytest.raises(LibraryError):
        service.detail(bid, 'r1', reviewer)

    moved = service.detail(bid, 'r2', reviewer)['items'][0]
    assert moved['saved'] == {} and 'saved' not in moved['history'][-1]
    admin_view = service.detail(bid, 'dev', manager)
    assert admin_view['items'][0]['history'][-1]['saved']['comment'] == 'previous evaluator draft'
    assert admin_view['assignment']['progress'][0]['assigned'] == 2
    submitted=service.action(bid, moved['id'], 'submit', decision(moved), 'r2', reviewer)
    progress=service.detail(bid, 'dev', manager)
    assert progress['summary']['submitted'] == 1
    assert progress['summary']['completion_rate'] == 0.5
    assert progress['assignment']['progress'] == [
        {'reviewer': 'r2', 'name': 'r2', 'assigned': 2, 'submitted': 1}
    ]
    with pytest.raises(LibraryError):
        service.assign(bid, {
            'version': submitted['version'], 'item_id': moved['id'], 'reviewer': 'r1', 'reason': '换班'
        }, 'dev', manager)

def test_assignment_commits_while_dataset_backup_holds_the_file_lock(setup):
    from app.services.dataset_persistence import dataset_lock

    lib, service, body, _ = setup
    batch = service.create(dict(body, request_id='lock-assigned', assignment_mode='assigned'), 'dev')
    plan = {'version': 1, 'allocations': [{'reviewer': 'r1', 'count': 2}]}

    with ThreadPoolExecutor(max_workers=1) as executor:
        with dataset_lock(lib.root.parent):
            result = executor.submit(service.assign, batch['id'], plan, 'dev', ['develop'])
            assert result.result(timeout=3) == {'assigned': 2}
    assert service.detail(batch['id'], 'r1', ['review'])['summary']['total'] == 2


def test_legacy_claim_batch_progress_is_visible_to_manager(setup):
    _, service, _, batch = setup
    service.claim_many(batch['id'], 1, 'r1', ['review'])
    result = service.detail(batch['id'], 'dev', ['develop'])
    assert result['assignment'] == {
        'unassigned': 1,
        'progress': [{'reviewer': 'r1', 'name': 'r1', 'assigned': 1, 'submitted': 0}],
    }
    assert 'assignment' not in service.detail(batch['id'], 'r1', ['review'])


@pytest.mark.parametrize(('conclusion','tags','comment','valid'),[
    ('pass', [], '', True),
    ('needs_changes', ['缺少依据'], '', True),
    ('reject', ['事实错误'], '', True),
    ('reject', [], '', False),
    ('needs_changes', ['其他'], '', False),
    ('needs_changes', ['其他'], '依据不完整', True),
])
def test_quick_review_uses_conclusion_and_reason_tags(setup, conclusion, tags, comment, valid):
    _, service, body, _ = setup
    batch = service.create(dict(body, count=1, request_id='quick', scoring_mode='quick'), 'dev')
    assert batch['template']['dimensions'] == []
    [item_id] = service.claim_many(batch['id'], 1, 'r1', ['review'])['claimed']
    [item] = service.detail(batch['id'], 'r1', ['review'])['items']
    payload = dict(version=item['version'], request_id='quick-decision',
                   conclusion=conclusion, tags=tags, comment=comment)
    if not valid:
        with pytest.raises(LibraryError):
            service.action(batch['id'], item_id, 'submit', payload, 'r1', ['review'])
        return
    submitted = service.action(batch['id'], item_id, 'submit', payload, 'r1', ['review'])
    assert submitted['decision']['scores'] == {}
    assert service.detail(batch['id'], 'dev', ['develop'])['summary']['submitted'] == 1


def test_legacy_batch_accepts_quick_submissions_and_keeps_detailed_scores(setup):
    _, service, _, batch = setup
    bid = batch['id']
    service.claim_many(bid, 2, 'r1', ['review'])
    first, second = service.detail(bid, 'r1', ['review'])['items']
    service.action(bid, first['id'], 'submit', decision(first), 'r1', ['review'])

    quick = dict(version=second['version'], request_id='quick-legacy', scoring_mode='quick',
                 conclusion='needs_changes', tags=['缺少依据'])
    service.action(bid, second['id'], 'submit', quick, 'r1', ['review'])

    result = service.detail(bid, 'dev', ['develop'])
    assert result['summary']['submitted'] == 2
    assert result['summary']['dimensions']['correctness']['5'] == 1
    assert result['items'][0]['decision']['scores'] == decision(first)['scores']
    assert result['items'][1]['decision']['scores'] == {}


def test_skip_assigned_review_while_backup_holds_dataset_lock(setup):
    from app.services.dataset_persistence import dataset_lock

    lib, service, body, _ = setup
    batch = service.create(dict(body, request_id='skip-during-backup', assignment_mode='assigned'), 'dev')
    bid = batch['id']
    service.assign(bid, {'version': 1, 'allocations': [{'reviewer': 'r1', 'count': 1}]}, 'dev', ['develop'])
    [item] = service.detail(bid, 'r1', ['review'])['items']
    draft = {'conclusion': 'reject', 'tags': []}
    with ThreadPoolExecutor(max_workers=1) as executor:
        with dataset_lock(lib.root.parent):
            result = executor.submit(service.action, bid, item['id'], 'save', {
                'version': item['version'], 'draft': draft, 'skipped': True
            }, 'r1', ['review'])
            updated = result.result(timeout=3)

    assert updated['skipped'] and updated['saved'] == draft
    assert updated['owner'] == 'r1' and updated['status'] == 'claimed'
    assert updated['version'] == item['version'] + 1
    review = service.detail(bid, 'r1', ['review'])
    assert review['summary']['skipped'] == 1 and review['summary']['submitted'] == 0
    assert review['version'] == batch['version'] + 1


def test_submit_reviews_during_backup_returns_scoped_summary_without_samples(setup):
    from app.services.dataset_persistence import dataset_lock

    lib, service, body, _ = setup
    batch = service.create(dict(body, request_id='submit-during-backup', assignment_mode='assigned'), 'dev')
    bid = batch['id']
    service.assign(bid, {'version': 1, 'allocations': [
        {'reviewer': 'r1', 'count': 1}, {'reviewer': 'r2', 'count': 1}
    ]}, 'dev', ['develop'])
    [first] = service.detail(bid, 'r1', ['review'])['items']
    [second] = service.detail(bid, 'r2', ['review'])['items']

    with ThreadPoolExecutor(max_workers=1) as executor:
        with dataset_lock(lib.root.parent):
            result = executor.submit(service.action, bid, first['id'], 'submit', decision(first),
                                     'r1', ['review'], include_summary=True).result(timeout=3)
            assert result['item']['decision']['conclusion'] == 'pass'
            assert result['batch']['status'] == 'in_progress'
            assert result['batch']['reviewers'] == ['r1']
            assert result['batch']['summary']['submitted'] == result['batch']['summary']['total'] == 1
            assert 'items' not in result['batch'] and 'assignment' not in result['batch']

            result = executor.submit(service.action, bid, second['id'], 'submit', decision(second),
                                     'r2', ['develop', 'review'], include_summary=True).result(timeout=3)
            assert result['batch']['status'] == 'completed' and result['batch']['summary']['pass'] == 2
            assert 'items' not in result['batch']
            assert [entry['submitted'] for entry in result['batch']['assignment']['progress']] == [1, 1]
    assert service.action(bid, second['id'], 'submit', decision(second),
                          'r2', ['develop', 'review'], include_summary=True) == result
