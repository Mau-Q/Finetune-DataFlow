from concurrent.futures import ThreadPoolExecutor
import pytest
from app.services.team_store import TeamStore
from app.services.data_library import LibraryError

PASS='isolated-test-password-123'


def test_sessions_accounts_and_membership(tmp_path):
    s=TeamStore(tmp_path/'state');uid=s.initialize('owner',PASS,tmp_path/'legacy')
    token,csrf=s.login('owner',PASS,'test');actor=s.identity(token)
    s.create_user(actor,'reader',PASS)
    reader,_=s.login('reader',PASS,'test');rid=s.identity(reader)['id']
    assert s.projects(rid)==[]
    with pytest.raises(LibraryError):s.access(rid,'default')
    s.member(actor,'default',rid,['review'],0)
    assert s.access(rid,'default')['roles']==['review']
    with pytest.raises(LibraryError):s.member(actor,'default',rid,['develop'],0)
    s.disable(actor,rid,False)
    with pytest.raises(LibraryError):s.identity(reader)
    with pytest.raises(LibraryError):s.disable(actor,uid,False)
    with pytest.raises(LibraryError):
        s.reset_user_password(actor,uid,PASS)
    assert s.identity(token)['id'] == uid
    assert TeamStore(s.root).projects(uid)[0]['id']=='default'


def test_concurrent_membership_conflict(tmp_path):
    s=TeamStore(tmp_path);uid=s.initialize('owner',PASS,tmp_path/'legacy');token,_=s.login('owner',PASS,'test');a=s.identity(token)
    def save(roles):
        try:s.member(a,'default',uid,roles,1);return 200
        except LibraryError as e:return e.status
    with ThreadPoolExecutor(2) as pool:assert sorted(pool.map(save,[['manage','review'],['manage','develop']]))==[200,409]


def test_revoked_project_disappears_and_reset_preserves_account_state(tmp_path):
    s=TeamStore(tmp_path);s.initialize('owner',PASS,tmp_path/'legacy');token,_=s.login('owner',PASS,'test');actor=s.identity(token)
    member=s.create_user(actor,'reviewer',PASS)
    uid=member['user_id']
    s.member(actor,'default',uid,['review'],0)
    s.member(actor,'default',uid,[],1)
    assert s.projects(uid)==[]
    with pytest.raises(LibraryError):s.access(uid,'default')
    member_token,_=s.login('reviewer',PASS,'test')
    s.reset_user_password(actor,uid,'new-isolated-test-password')
    with pytest.raises(LibraryError):s.identity(member_token)
    with pytest.raises(LibraryError):s.login('reviewer',PASS,'test')
    assert s.login('reviewer','new-isolated-test-password','test')


def test_existing_admins_are_migrated_without_losing_project_grants(tmp_path):
    state = tmp_path / 'team'
    workspace = tmp_path / 'legacy'
    store = TeamStore(state)
    owner = store.initialize('owner', PASS, workspace)
    owner_token, _ = store.login('owner', PASS, 'test')
    invited = store.create_user(store.identity(owner_token), 'previous-admin', PASS, [
        {'project': 'default', 'permissions': ['reviews.participate']},
    ])
    member_token, _ = store.login('previous-admin', PASS, 'test')

    with store.tx() as c:
        c.execute('DROP INDEX single_lan_admin')
        c.execute('UPDATE users SET admin=1 WHERE id=?', (invited['user_id'],))
        c.execute("INSERT INTO users(id,name,password,admin,enabled) VALUES('local-development','本地开发者','unusable',1,0)")
        c.execute("INSERT INTO projects VALUES('second','另一个项目',?)", (str(tmp_path / 'secondary'),))
        c.execute("INSERT INTO members(project,user,roles) VALUES('second','local-development','manage')")

    upgraded = TeamStore(state)
    assert upgraded.identity(owner_token)['id'] == owner
    assert upgraded.identity(owner_token)['admin'] == 1
    assert upgraded.identity(member_token)['admin'] == 0
    assert upgraded.projects(invited['user_id'])[0]['permissions'] == ['reviews.participate']
    assert upgraded.access(owner, 'second')['id'] == 'second'
    with upgraded.tx() as c:
        assert c.execute("SELECT 1 FROM users WHERE id='local-development'").fetchone() is None
        assert c.execute("SELECT name FROM deleted_users WHERE id='local-development'").fetchone()[0] == '本地开发者'


def test_upgrade_local_only_workspace_preserves_projects_and_invalidates_legacy_session(tmp_path):
    from app.services.team_store import digest

    workspace = tmp_path / 'workspace'
    state = tmp_path / 'state'
    prior = TeamStore(state)
    with prior.tx() as c:
        c.execute("INSERT INTO users(id,name,password) VALUES('local-development','本地开发者','unusable')")
        c.execute("INSERT INTO projects VALUES('default','默认工作区',?)", (str(workspace),))
        c.execute("INSERT INTO projects VALUES('second','另一个项目',?)", (str(tmp_path / 'second'),))
        c.execute("INSERT INTO members(project,user,roles) VALUES('second','local-development','manage')")
        c.execute("INSERT INTO users(id,name,password) VALUES('member','member','unusable')")
        c.execute("INSERT INTO members(project,user,roles) VALUES('default','member','reviews.participate')")
        c.execute("INSERT INTO sessions VALUES(?,'local-development','old-csrf',9999999999,'default')", (digest('old-session'),))

    upgraded = TeamStore(state)
    assert not upgraded.is_initialized()
    with pytest.raises(LibraryError, match='请登录'):
        upgraded.identity('old-session')
    uid = upgraded.initialize('admin', PASS, tmp_path / 'new-path')
    assert upgraded.is_initialized()
    token, _ = upgraded.login('admin', PASS, 'test')
    assert TeamStore(state).identity(token)['admin'] == 1
    assert uid == 'local-development'
    assert upgraded.access(uid, 'default')['root'] == str(workspace)
    assert upgraded.access(uid, 'second')['id'] == 'second'
    assert upgraded.projects('member')[0]['permissions'] == ['reviews.participate']


def test_legacy_initialization_is_reentrant_safe_and_preserves_identity(tmp_path):
    import json,hashlib
    from app.services.data_library import DataLibrary
    from app.schemas.data_library import DraftCreate
    legacy=tmp_path/'legacy';lib=DataLibrary(legacy/'data/library');d=lib.create_draft(DraftCreate(name='历史草稿',modality='text',training_type='sft'))
    prefs=legacy/'data/user_preferences.json';prefs.write_text(json.dumps({'language':'cn','theme':'light'}))
    before={p.relative_to(legacy):hashlib.sha256(p.read_bytes()).hexdigest() for p in legacy.rglob('*') if p.is_file()}
    s=TeamStore(tmp_path/'state');uid=s.initialize('owner',PASS,legacy)
    with pytest.raises(LibraryError):s.initialize('another',PASS,legacy)
    assert {p.relative_to(legacy):hashlib.sha256(p.read_bytes()).hexdigest() for p in legacy.rglob('*') if p.is_file()}==before
    assert lib._get('drafts',d['id'])['name']=='历史草稿'
    with s.tx() as c:assert json.loads(c.execute('SELECT preferences FROM users WHERE id=?',(uid,)).fetchone()[0])=={'language':'cn','theme':'light'}
    assert TeamStore(s.root).projects(uid)[0]['id']=='default'


def test_upgrade_invalidates_old_invitations_and_keeps_pending_accounts(tmp_path):
    store = TeamStore(tmp_path / 'state')
    store.initialize('owner', PASS, tmp_path / 'legacy')
    token, _ = store.login('owner', PASS, 'test')
    with store.tx() as connection:
        connection.execute("INSERT INTO users(id,name,password) VALUES('pending','pending','unusable')")
        connection.execute("INSERT INTO members(project,user,roles) VALUES('default','pending','reviews.participate')")
        connection.execute('CREATE TABLE invitations(token TEXT PRIMARY KEY, user TEXT REFERENCES users(id), expires REAL)')
        connection.execute("INSERT INTO invitations VALUES('old-token','pending',9999999999)")

    upgraded = TeamStore(store.root)
    with upgraded.tx() as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='invitations'").fetchone() is None
    with pytest.raises(LibraryError):
        upgraded.login('pending', PASS, 'test')
    upgraded.reset_user_password(upgraded.identity(token), 'pending', PASS)
    reset_token, _ = upgraded.login('pending', PASS, 'test')
    assert upgraded.identity(reset_token)['id'] == 'pending'
    assert upgraded.projects('pending')[0]['permissions'] == ['reviews.participate']
