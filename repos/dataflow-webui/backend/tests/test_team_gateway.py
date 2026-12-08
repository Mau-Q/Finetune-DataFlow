import httpx
from fastapi import FastAPI,Request
from fastapi.testclient import TestClient
from app.team_gateway import create_gateway
from app.services.team_store import TeamStore

PASS='isolated-password-test-123'


class FakeWorkers:
    def __init__(self):self.calls=[];self.message="safe";self.error=False
    async def client(self,project):
        app=FastAPI()
        @app.api_route('/{path:path}',methods=['GET','POST','PUT','DELETE'])
        async def resource(path:str,request:Request):
            self.calls.append((project['id'],path))
            if self.error:return {'success':False,'message':'missing','meta':{'http_status':404}}
            return {'code':200,'data':{'project':project['id'],'api_key':'secret-that-must-not-leak','log_message':self.message}}
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker')
    async def close(self):pass


def login(client,name='owner',password=PASS):
    r=client.post('/team/login',json={'name':name,'password':password},headers={'Origin':'http://testserver'})
    assert r.status_code==200,r.text
    client.headers.update({'Origin':'http://testserver','X-CSRF-Token':r.json()['csrf']})
    return client.get('/team/me').json()


def test_gateway_isolation_revocation_and_versions(tmp_path):
    workers=FakeWorkers();app=create_gateway(tmp_path/'state',workers,secure=False);s=app.state.store;s.initialize('owner',PASS,tmp_path/'legacy')
    with TestClient(app) as owner, TestClient(app) as reader, TestClient(app) as other:
        assert owner.get('/api/v1/library/drafts').status_code==401
        a=login(owner)
        inv=s.create_user(a,'reader',PASS);s.member(a,'default',inv['user_id'],['review'],0)
        inv2=s.create_user(a,'other',PASS)
        p=owner.post('/team/projects',json={'name':'Second'}).json()['id']
        s.member(a,p,inv2['user_id'],['develop'],0)
        login(reader,'reader');login(other,'other')
        owner.headers['X-Project-ID']='default';reader.headers['X-Project-ID']='default';other.headers['X-Project-ID']=p
        assert owner.get('/api/v1/library/drafts').json()['data']['api_key']=='****'
        assert other.get('/api/v1/library/drafts').json()['data']['project']==p
        other.headers['X-Project-ID']='default'
        for path in ['/api/v1/library/drafts/foreign','/api/v1/tasks/execution/foreign/logs','/api/v1/generation/releases/foreign/download']:
            assert other.get(path).status_code==404
        for path in ['/api/v1/pipelines/','/api/v1/serving/','/api/v1/library/materials','/api/v1/datasets/list_dir?path=/etc']:
            assert reader.get(path).status_code==403
        assert reader.post('/api/v1/generation/drafts/x/publish',json={}).status_code==403
        assert owner.post('/api/v1/agent/start',json={}).status_code==403
        assert owner.get('/mcp').status_code==403
        assert owner.get('/data/datasets.sqlite3').status_code==404
        owner.headers['If-Match']='0'
        assert owner.put('/api/v1/pipelines/x',json={}).status_code==200
        assert owner.put('/api/v1/pipelines/x',json={}).status_code==409
        owner.headers['If-Match']='1'
        assert owner.post('/api/v1/library/materials/register',json={'path':'/etc/passwd'}).status_code==403
        assert owner.post('/api/v1/pipelines/',json={'config':{'output_dir':'/etc'}}).status_code==403
        reader.post('/api/v1/preferences/',json={'theme':'dark'})
        assert owner.get('/api/v1/preferences/').json()['data']['theme']=='light'
        assert reader.get('/api/v1/preferences/').json()['data']['theme']=='dark'
        assert owner.post('/team/logout',json={}).status_code==200
        assert owner.get('/team/me').status_code==401


def test_csrf_origin_and_login_rate_limit(tmp_path):
    app=create_gateway(tmp_path/'state',FakeWorkers(),secure=False);app.state.store.initialize('owner',PASS,tmp_path/'legacy')
    with TestClient(app) as client:
        assert client.post('/team/login',json={}).status_code==403
        assert client.post('/team/login',json={},headers={'Origin':'https://attacker'}).status_code==403
        login(client)
        assert client.post('/team/projects',json={'name':'x'},headers={'X-CSRF-Token':'wrong'}).status_code==403
        for _ in range(10):client.post('/team/login',json={'name':'bad','password':'wrong'},headers={'Origin':'http://testserver'})
        assert client.post('/team/login',json={'name':'bad','password':'wrong'},headers={'Origin':'http://testserver'}).status_code==429


def test_created_user_gets_only_granted_project_permissions(tmp_path):
    app = create_gateway(tmp_path/'state', FakeWorkers(), secure=False)
    app.state.store.initialize('owner', PASS, tmp_path/'legacy')
    with TestClient(app) as owner, TestClient(app) as member:
        login(owner)
        grants = ['datasets.view', 'reviews.participate']
        created = owner.post('/team/users', json={'name': 'member', 'password': PASS, 'project_grants': [
            {'project': 'default', 'permissions': grants},
        ]})
        assert created.status_code == 201, created.text
        account_record = created.json()
        account = login(member,'member')
        assert account['admin'] == 0
        assert account['name'] == 'member'
        assert account['permission_groups']['协作与人工测评']['reviews.participate'] == '参与评测'
        assert member.get('/team/permissions').status_code == 403
        assert set(account['projects'][0]['permissions']) == set(grants)
        member.headers['X-Project-ID'] = 'default'
        assert member.get('/api/v1/library/drafts').status_code == 200
        assert member.post('/api/v1/team-data/reviews/b/claim',json={'count':1}).status_code == 200
        assert member.post('/api/v1/generation/drafts/d/publish',json={}).status_code == 403
        assert member.get('/api/v1/generation/releases/r/download').status_code == 403
        assert member.get('/api/v1/serving/').status_code == 403
        path = '/team/projects/default/members/'+account_record['user_id']
        assert member.put(path,json={'permissions':['datasets.publish'],'version':1}).status_code == 403
        assert owner.put(path,json={'permissions':['sources.view'],'version':1}).status_code == 200
        assert member.get('/api/v1/library/drafts').status_code == 403
        assert member.get('/api/v1/datasets/').status_code == 200
        assert member.post('/api/v1/team-data/reviews/b/claim',json={'count':1}).status_code == 403


def test_create_user_and_update_multiple_projects_atomically(tmp_path):
    app = create_gateway(tmp_path / 'state', FakeWorkers(), secure=False, local_mode=False)
    app.state.store.initialize('owner', PASS, tmp_path / 'legacy')
    with TestClient(app) as owner, TestClient(app) as member:
        login(owner)
        second = owner.post('/team/projects', json={'name': '第二个项目'}).json()['id']
        initial = [
            {'project': 'default', 'permissions': ['reviews.participate']},
            {'project': second, 'permissions': ['datasets.edit']},
        ]
        create_path = '/team/users'
        assert owner.post(create_path, json={'name': 'reviewer', 'password': PASS, 'admin': True}).status_code == 400
        assert owner.post(create_path, json={'name': 'reviewer', 'password': PASS, 'project_grants': initial + [
            {'project': 'missing', 'permissions': ['datasets.view']},
        ]}).status_code == 404
        created = owner.post(create_path, json={'name': 'reviewer', 'password': PASS, 'project_grants': initial})
        assert created.status_code == 201, created.text
        result = created.json()
        account = login(member, 'reviewer')
        assert {p['id']: p['permissions'] for p in account['projects']} == {
            'default': ['reviews.participate'],
            second: ['datasets.edit', 'datasets.view'],
        }
        path = f"/team/users/{result['user_id']}/project-grants"
        changes = [
            {'project': 'default', 'permissions': [], 'version': 1},
            {'project': second, 'permissions': ['sources.view'], 'version': 1},
        ]
        assert member.put(path, json={'project_grants': changes}).status_code == 403
        stale = [changes[0], {**changes[1], 'version': 0}]
        assert owner.put(path, json={'project_grants': stale}).status_code == 409
        assert len(member.get('/team/me').json()['projects']) == 2
        assert owner.put(path, json={'project_grants': changes}).status_code == 200
        remaining = member.get('/team/me').json()['projects']
        assert [(p['id'], p['permissions']) for p in remaining] == [(second, ['sources.view'])]


def test_admin_can_change_own_password_to_short_value(tmp_path):
    app = create_gateway(tmp_path / 'state', FakeWorkers(), secure=False, local_mode=False)
    app.state.store.initialize('owner', PASS, tmp_path / 'workspace')
    with TestClient(app) as owner:
        login(owner)
        assert owner.post('/team/password', json={'current': PASS, 'password': ''}).status_code == 400
        assert owner.post('/team/password', json={'current': PASS, 'password': 'short'}).status_code == 200
        assert owner.get('/team/me').status_code == 401
        assert owner.post('/team/login', json={'name': 'owner', 'password': PASS}).status_code == 401
        assert owner.post('/team/login', json={'name': 'owner', 'password': 'short'}).status_code == 200
        assert owner.get('/team/me').json()['admin'] == 1


def test_admin_can_reset_and_delete_member_without_losing_history(tmp_path):
    app = create_gateway(tmp_path / 'state', FakeWorkers(), secure=False, local_mode=False)
    owner_id = app.state.store.initialize('owner', PASS, tmp_path / 'workspace')
    initial_password = 'read'
    replacement_password = 'next'
    with TestClient(app) as owner, TestClient(app) as member:
        login(owner)
        payload = {'name': 'member', 'password': initial_password, 'project_grants': [
            {'project': 'default', 'permissions': ['reviews.participate']},
        ]}
        created = owner.post('/team/users', json=payload)
        uid = created.json()['user_id']
        assert created.status_code == 201
        assert set(created.json()) == {'user_id', 'name'}
        login(member, 'member', initial_password)
        path = f'/team/users/{uid}'
        assert member.delete(path).status_code == 403
        assert member.post('/team/users', json={**payload, 'name': 'another'}).status_code == 403
        assert owner.delete(f'/team/users/{owner_id}').status_code == 409
        assert owner.delete(path, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
        reset = owner.put(path + '/password', json={'password': replacement_password})
        assert reset.status_code == 200
        assert member.get('/team/me').status_code == 401
        assert member.post('/team/login', json={'name': 'member', 'password': initial_password}).status_code == 401
        logged_in = member.post('/team/login', json={'name': 'member', 'password': replacement_password})
        assert logged_in.status_code == 200
        assert member.get('/team/me').json()['projects'][0]['permissions'] == ['reviews.participate']

        assert owner.delete(path).status_code == 200
        assert member.get('/team/me').status_code == 401
        assert member.post('/team/login', json={'name': 'member', 'password': replacement_password}).status_code == 401
        assert uid not in {row['id'] for row in owner.get('/team/users').json()}
        assert uid not in {row['id'] for row in owner.get('/team/projects/default/reviewers').json()}
        recreated = owner.post('/team/users', json={**payload, 'project_grants': []})
        assert recreated.status_code == 201
        assert recreated.json()['user_id'] != uid
        history = owner.get('/team/audit?project=default').json()
        assert any(row['action'] == 'delete-user' and row['object'] == uid and row['object_name'] == 'member'
                   for row in history)
        assert any(row['action'] == 'membership' and row['object'] == uid for row in history)


def test_legacy_serving_ownership_and_explicit_model_grants(tmp_path):
    import json

    workspace = tmp_path / 'workspace'
    app = create_gateway(tmp_path / 'state', FakeWorkers(), secure=False, local_mode=False)
    store = app.state.store
    store.initialize('owner', PASS, workspace)
    with TestClient(app) as owner, TestClient(app) as member:
        actor = login(owner)
        uid = store.create_user(actor, 'developer', PASS)['user_id']
        store.member(actor, 'default', uid, ['develop'], 0)
        login(member, 'developer')
        member.headers.update({'X-Project-ID': 'default', 'If-Match': '0'})
        registry = workspace / 'data' / 'serving_registry.yaml'
        registry.parent.mkdir(parents=True, exist_ok=True)
        personal = [{'name': 'execution_location', 'value': 'personal'}]
        registry.write_text(json.dumps({
            'mine': {'owner': uid, 'params': personal},
            'other': {'owner': actor['id'], 'params': personal},
            'shared': {'params': []},
        }), encoding='utf-8')

        serving = '/api/v1/serving'
        assert member.post(serving + '/shared/test', json={}).status_code == 403
        assert member.put(serving + '/other', json={}).status_code == 403
        tested = member.post(serving + '/mine/test', json={})
        assert tested.status_code == 200, tested.text
        member.headers['If-Match'] = tested.headers['X-Resource-Version']

        store.member(actor, 'default', uid, ['models.call'], 1)
        assert member.put(serving + '/shared', json={}).status_code == 403
        assert member.post(serving + '/other/test', json={}).status_code == 403
        assert member.post(serving + '/shared/test', json={}).status_code == 200


def test_visualization_and_storage_grants_work_independently(tmp_path):
    app = create_gateway(tmp_path / 'state', FakeWorkers(), secure=False, local_mode=False)
    store = app.state.store
    store.initialize('owner', PASS, tmp_path / 'workspace')
    storage = '/api/v1/tasks/result-storage'
    visual = '/api/v1/visualization'
    with TestClient(app) as owner, TestClient(app) as member:
        actor = login(owner)
        account = store.create_user(actor, 'limited', PASS)
        uid = account['user_id']
        login(member, 'limited')
        member.headers.update({'X-Project-ID': 'default', 'If-Match': '0'})

        store.member(actor, 'default', uid, ['visualization.view'], 0)
        for endpoint in ('datasets', 'analysis', 'sources/source/preview', 'drafts/draft/preview'):
            assert member.get(f'{visual}/{endpoint}').status_code == 200
        for endpoint in ('datasets/', 'library/drafts', 'pipelines/', 'tasks/execution/task/log'):
            assert member.get(f'/api/v1/{endpoint}').status_code == 403
        assert member.get(storage).status_code == 403

        store.member(actor, 'default', uid, ['project.storage'], 1)
        assert member.get(storage).status_code == 200
        assert member.get(f'{visual}/datasets').status_code == 403
        root = str(tmp_path / 'workspace' / 'results')
        saved = member.put(storage, json={'output_root': root})
        assert saved.status_code == 200, saved.text
        member.headers['If-Match'] = saved.headers['X-Resource-Version']

        store.member(actor, 'default', uid, ['workflow.edit', 'workflow.run'], 2)
        assert member.get(storage).status_code == 200
        assert member.get('/api/v1/library/drafts?visible_only=true').status_code == 403
        assert member.put(storage, json={'output_root': root}).status_code == 403
        assert member.post(storage + '/check', json={'output_root': root}).status_code == 403
        checked = member.post(storage + '/check', json={})
        assert checked.status_code == 200, checked.text
        member.headers['If-Match'] = checked.headers['X-Resource-Version']
        submitted = member.post('/api/v1/tasks/execute-async?pipeline_id=fixture', json={
            'collection_target': {'mode': 'new', 'name': 'New output'},
        })
        assert submitted.status_code == 200, submitted.text


def test_permission_template_lifecycle(tmp_path):
    state = tmp_path / 'state'
    app = create_gateway(state, FakeWorkers(), secure=False)
    app.state.store.initialize('owner', PASS, tmp_path / 'legacy')
    catalog_path = '/team/permissions'
    template_path = catalog_path + '/templates'
    grants = ['reviews.participate']
    custom = {'name': '论文评测', 'permissions': grants}
    with TestClient(app) as owner, TestClient(app) as member:
        login(owner)
        catalog = owner.get(catalog_path).json()
        default = next(entry for entry in catalog['template_entries'] if entry['name'] == '仅评测')
        assert catalog['templates']['仅评测'] == grants
        created = owner.post('/team/users', json={'name': 'reviewer', 'password': PASS, 'project_grants': [
            {'project': 'default', 'permissions': grants},
        ]})
        assert created.status_code == 201
        login(member, 'reviewer')
        assert member.get(catalog_path).status_code == 403
        assert member.post(template_path, json=custom).status_code == 403
        assert owner.post(template_path, json=custom, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
        assert owner.post(template_path, json={**custom, 'permissions': ['invalid']}).status_code == 400

        created = owner.post(template_path, json=custom)
        assert created.status_code == 200, created.text
        assert created.json()['templates']['论文评测'] == grants
        assert owner.post(template_path, json=custom).status_code == 409
        entry = next(entry for entry in created.json()['template_entries'] if entry['name'] == '论文评测')
        entry_path = f"{template_path}/{entry['id']}"
        updated = {'name': '来源查看', 'permissions': ['sources.view'], 'version': entry['version']}
        assert member.put(entry_path, json=updated).status_code == 403
        assert member.delete(entry_path, params={'version': entry['version']}).status_code == 403
        result = owner.put(entry_path, json=updated)
        assert result.status_code == 200, result.text
        assert result.json()['templates']['来源查看'] == ['sources.view']
        assert '论文评测' not in result.json()['templates']
        assert owner.delete(entry_path, params={'version': entry['version']}).status_code == 409
        assert owner.delete(entry_path, params={'version': entry['version'] + 1}).status_code == 200
        assert owner.delete(f"{template_path}/{default['id']}", params={'version': default['version']}).status_code == 200
        assert member.get('/team/me').json()['projects'][0]['permissions'] == grants

    restarted = create_gateway(state, FakeWorkers(), secure=False)
    with TestClient(restarted) as owner:
        login(owner)
        assert set(owner.get(catalog_path).json()['templates']) == {'只读', '数据开发'}


def test_review_context_can_be_framed_only_on_same_origin(tmp_path):
    app=create_gateway(tmp_path/'state',FakeWorkers(),secure=False)
    app.state.store.initialize('owner',PASS,tmp_path/'legacy')
    with TestClient(app) as client:
        login(client)
        client.headers['X-Project-ID']='default'
        context=client.get('/api/v1/team-data/reviews/b/items/i/context/c')
        assert context.status_code==200
        assert context.headers['X-Frame-Options']=='SAMEORIGIN'
        assert client.get('/api/v1/library/drafts').headers['X-Frame-Options']=='DENY'


def test_review_delete_route_requires_develop_permission(tmp_path):
    app=create_gateway(tmp_path/'state',FakeWorkers(),secure=False)
    store=app.state.store
    store.initialize('owner',PASS,tmp_path/'legacy')
    with TestClient(app) as owner, TestClient(app) as reviewer:
        account=login(owner)
        reviewer_record=store.create_user(account,'reviewer',PASS)
        store.member(account,'default',reviewer_record['user_id'],['review'],0)
        login(reviewer,'reviewer')
        owner.headers['X-Project-ID']='default'
        reviewer.headers['X-Project-ID']='default'
        path='/api/v1/team-data/reviews/review_fixture'
        assert reviewer.request('DELETE',path,json={'version':1}).status_code==403
        assert owner.request('DELETE',path,json={'version':1}).status_code==200


def test_explicit_admin_entry_is_audited(tmp_path):
    app=create_gateway(tmp_path/'state',FakeWorkers(),secure=False);s=app.state.store;s.initialize('owner',PASS,tmp_path/'legacy')
    with TestClient(app) as client:
        a=login(client);pid=client.post('/team/projects',json={'name':'Project'}).json()['id']
        s.member(a,pid,a['id'],[],1)
        assert all(p['id']!=pid for p in client.get('/team/me').json()['projects'])
        assert client.post('/team/admin/projects/'+pid+'/enter',json={}).status_code==200
        assert client.get('/team/me').json()['project']==pid
        with s.tx() as c:assert c.execute("SELECT count(*) FROM audit WHERE action='system-admin-enter' AND project=?",(pid,)).fetchone()[0]==1


def test_nested_credentials_embedded_logs_and_legacy_http_status(tmp_path):
    import json
    workers=FakeWorkers();legacy=tmp_path/'legacy';(legacy/'data').mkdir(parents=True)
    secret='isolated-fixture-credential-value'
    (legacy/'data/serving_registry.yaml').write_text(json.dumps({'service':{'params':[{'name':'api_key','value':secret}]}}))
    app=create_gateway(tmp_path/'state',workers,secure=False);app.state.store.initialize('owner',PASS,legacy)
    with TestClient(app) as client:
        login(client);client.headers['X-Project-ID']='default';workers.message='Upstream error included '+secret
        r=client.get('/api/v1/serving/')
        assert secret not in r.text and '****' in r.text
        workers.error=True
        assert client.get('/api/v1/library/drafts/missing').status_code==404


def test_development_keeps_native_local_paths_and_csrf(tmp_path):
    app = create_gateway(tmp_path/'state', FakeWorkers(), secure=False,
                         local_mode=True)
    app.state.store.initialize('admin', PASS, tmp_path/'workspace')
    with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 1)) as client:
        client.headers['Origin'] = 'http://127.0.0.1'
        result = client.post('/team/login', json={'name': 'admin', 'password': PASS})
        assert result.status_code == 200
        client.headers.update({'X-CSRF-Token': result.json()['csrf'], 'If-Match': '0', 'X-Project-ID': 'default'})
        # Local output directories may live outside the backend workspace.
        response = client.post('/api/v1/library/materials/register',
                               json={'path': str(tmp_path/'external source.txt')})
        assert response.status_code == 200, response.text
        client.headers['X-CSRF-Token'] = 'wrong'
        assert client.post('/api/v1/library/inputs/choose-local').status_code == 403

def test_review_management_combines_creation_and_assignment(tmp_path):
    workers = FakeWorkers()
    app = create_gateway(tmp_path/'state', workers, secure=False)
    store = app.state.store
    store.initialize('owner', PASS, tmp_path/'workspace')
    with TestClient(app) as owner, TestClient(app) as dispatcher, TestClient(app) as reviewer:
        admin = login(owner)
        def account(name, grants):
            return store.create_user(admin, name, PASS, [{'project':'default','permissions':grants}])['user_id']
        manager = account('dispatcher', ['reviews.manage'])
        target = account('reviewer', ['reviews.participate'])
        inactive = account('inactive', ['reviews.participate'])
        with store.tx() as c:
            c.execute('UPDATE members SET roles=? WHERE user=?', ('reviews.assign', manager))
            c.execute('INSERT INTO permission_templates (id,name,permissions) VALUES(?,?,?)',
                      ('legacy-dispatch', '旧分配模板', '["reviews.assign","reviews.manage"]'))
        catalog = owner.get('/team/permissions').json()
        assert 'reviews.assign' not in catalog['groups']['协作与人工测评']
        assert catalog['templates']['旧分配模板'] == ['reviews.manage']
        memberships = owner.get('/team/projects/default/members').json()
        assert next(m for m in memberships if m['user'] == manager)['permissions'] == ['reviews.manage']
        store.disable(admin, inactive, False)
        assert login(dispatcher, 'dispatcher')['admin'] == 0
        login(reviewer, 'reviewer')
        dispatcher.headers['X-Project-ID'] = reviewer.headers['X-Project-ID'] = 'default'
        base='/api/v1/team-data/reviews'
        plan={'version':1,'allocations':[{'reviewer':target,'count':1}]}
        assert dispatcher.get(base).status_code == 200
        assert dispatcher.get('/api/v1/library/drafts').status_code == 200
        assert dispatcher.post(base, json={'assignment_mode':'assigned'}).status_code == 200
        assert reviewer.post(base, json={'assignment_mode':'assigned'}).status_code == 403
        assert reviewer.post(base+'/b/assign', json=plan).status_code == 403
        assert dispatcher.post(base+'/b/assign', json=plan).status_code == 200
        assert dispatcher.post(base+'/b/assign', json={
            'version':1,'item_id':'i','reviewer':inactive,'reason':'change'
        }).status_code == 400
        people=dispatcher.get('/team/projects/default/reviewers').json()
        assert target in {entry['id'] for entry in people}
        assert inactive not in {entry['id'] for entry in people}
