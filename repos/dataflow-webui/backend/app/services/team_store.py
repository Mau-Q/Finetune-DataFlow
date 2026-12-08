"""LAN identities and project membership. Sessions are opaque, revocable and server-side."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from pathlib import Path
from app.services.data_library import LibraryError
from app.services.team_permissions import ALL, LEGACY, TEMPLATES, canonical_grants, effective


LEGACY_LOCAL_USER = "local-development"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    if not isinstance(password, str) or not password:
        raise LibraryError('请输入密码')
    if len(password) > 1024:
        raise LibraryError('密码不能超过 1024 个字符')
    salt = salt or secrets.token_hex(16)
    value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return salt + ':' + value


def verify(password, stored):
    try:
        return hmac.compare_digest(password_hash(password, stored.split(':')[0]), stored)
    except (ValueError, TypeError):
        return False


class TeamStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / 'team.sqlite3'
        with self.tx() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL,
              password TEXT NOT NULL, admin INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
              preferences TEXT NOT NULL DEFAULT '{"language":"cn","theme":"light"}');
            CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS members(project TEXT REFERENCES projects(id), user TEXT REFERENCES users(id),
              roles TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(project,user));
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user TEXT REFERENCES users(id),
              csrf TEXT NOT NULL, expires REAL NOT NULL, project TEXT);
            CREATE TABLE IF NOT EXISTS deleted_users(id TEXT PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY, count INTEGER NOT NULL, since REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, project TEXT, action TEXT, object TEXT, time REAL, result TEXT);
            CREATE TABLE IF NOT EXISTS versions(project TEXT, object TEXT, version INTEGER, PRIMARY KEY(project,object));
            PRAGMA user_version=1;
            ''')
        with self.tx() as c:
            c.execute('DROP TABLE IF EXISTS invitations')
            exists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='permission_templates'").fetchone()
            if not exists:
                c.execute('''CREATE TABLE permission_templates(
                    id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL,
                    permissions TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)''')
                c.executemany(
                    'INSERT INTO permission_templates(id,name,permissions) VALUES(?,?,?)',
                    [(secrets.token_hex(12), name, json.dumps(grants)) for name, grants in TEMPLATES.items()],
                )
            # The initialization audit identifies the original LAN administrator.
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name='single_lan_admin'").fetchone():
                c.execute("""UPDATE users SET admin=0 WHERE admin<>0 AND id IS NOT (
                    SELECT actor FROM audit WHERE action='migration-v1' AND object='legacy-import' ORDER BY id LIMIT 1
                )""")
                c.execute('CREATE UNIQUE INDEX single_lan_admin ON users(admin) WHERE admin=1')
            self.retire_legacy_login(c)
        self.path.chmod(0o600)

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('BEGIN IMMEDIATE')
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    @staticmethod
    def audit(c, actor, project, action, obj='', result='ok'):
        c.execute('INSERT INTO audit(actor,project,action,object,time,result) VALUES(?,?,?,?,?,?)',
                  (actor, project, action, str(obj)[:240], time.time(), result))

    def retire_legacy_login(self, c):
        legacy = c.execute("SELECT name FROM users WHERE id=? AND password='unusable'",
                           (LEGACY_LOCAL_USER,)).fetchone()
        if not legacy:
            return
        c.execute('DELETE FROM sessions WHERE user=?', (LEGACY_LOCAL_USER,))
        admin = c.execute("SELECT id FROM users WHERE admin=1 AND enabled=1 AND password<>'unusable'").fetchone()
        if not admin:
            # Preserve the member ID for host-side administrator setup.
            return

        for membership in c.execute("SELECT project,roles FROM members WHERE user=? AND roles<>''",
                                    (LEGACY_LOCAL_USER,)).fetchall():
            project = membership['project']
            current = c.execute('SELECT roles,version FROM members WHERE project=? AND user=?',
                                (project, admin['id'])).fetchone()
            grants = set(membership['roles'].split(','))
            if current and current['roles']:
                grants.update(current['roles'].split(','))
            self.write_membership(c, admin, project, admin['id'], grants, current['version'] if current else 0)
        c.execute('INSERT OR IGNORE INTO deleted_users VALUES(?,?)', (LEGACY_LOCAL_USER, legacy['name']))
        c.execute('DELETE FROM members WHERE user=?', (LEGACY_LOCAL_USER,))
        c.execute('DELETE FROM users WHERE id=?', (LEGACY_LOCAL_USER,))
        self.audit(c, admin['id'], None, 'retire-local-login', LEGACY_LOCAL_USER)

    def is_initialized(self):
        with self.tx() as c:
            return bool(c.execute("SELECT 1 FROM users WHERE admin=1 AND enabled=1 AND password<>'unusable'").fetchone())

    def initialize(self, name, password, legacy_root):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or name.strip() == '本地开发者':
            raise LibraryError('管理员账号名无效')
        name = name.strip()
        hashed = password_hash(password)
        preferences = {'language': 'cn', 'theme': 'light'}
        root = Path(legacy_root).resolve()
        legacy_preferences = root / 'data/user_preferences.json'
        if legacy_preferences.is_file():
            saved = json.loads(legacy_preferences.read_text('utf-8'))
            preferences.update({k:saved[k] for k in ('language','theme') if k in saved})
        with self.tx() as c:
            if c.execute('SELECT 1 FROM users WHERE admin=1').fetchone():
                raise LibraryError('管理员已初始化', 409)
            if c.execute('SELECT 1 FROM users WHERE name=?', (name,)).fetchone():
                raise LibraryError('账号名已存在，请指定其他管理员账号名', 409)
            legacy = c.execute("SELECT id FROM users WHERE id=? AND password='unusable'",
                               (LEGACY_LOCAL_USER,)).fetchone()
            if legacy:
                uid = legacy['id']
                c.execute('UPDATE users SET name=?,password=?,admin=1,enabled=1 WHERE id=?', (name, hashed, uid))
                c.execute('DELETE FROM sessions WHERE user=?', (uid,))
            else:
                uid = 'u_' + secrets.token_hex(12)
                c.execute('INSERT INTO users(id,name,password,admin,preferences) VALUES(?,?,?,1,?)',
                          (uid, name, hashed, json.dumps(preferences)))
            c.execute("INSERT INTO projects VALUES('default','默认工作区',?) ON CONFLICT(id) DO NOTHING", (str(root),))
            c.execute("""INSERT INTO members(project,user,roles) VALUES('default',?,'manage,develop,review')
                         ON CONFLICT(project,user) DO UPDATE SET roles=excluded.roles,version=members.version+1""", (uid,))
            self.audit(c, uid, 'default', 'migration-v1', 'legacy-import')
            return uid

    def login(self, name, password, address):
        key = digest(address + ':' + str(name))
        with self.tx() as c:
            row = c.execute('SELECT * FROM attempts WHERE key=?', (key,)).fetchone()
            if row and row['since'] > time.time()-300 and row['count'] >= 10:
                raise LibraryError('登录尝试过多，请稍后重试', 429)
            c.execute('INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=CASE WHEN since<? THEN 1 ELSE count+1 END,since=CASE WHEN since<? THEN excluded.since ELSE since END',
                      (key, time.time(), time.time()-300, time.time()-300))
            user = c.execute('SELECT * FROM users WHERE name=?', (name,)).fetchone()
            valid = bool(user and user['enabled'] and verify(password, user['password']))
            if valid:
                c.execute('DELETE FROM attempts WHERE key=?', (key,))
                token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
                c.execute('INSERT INTO sessions VALUES(?,?,?,?,NULL)', (digest(token), user['id'], csrf, time.time()+43200))
                self.audit(c, user['id'], None, 'login')
                return token, csrf
        raise LibraryError('账号或密码无效', 401)

    def identity(self, token):
        with self.tx() as c:
            r = c.execute('SELECT u.id,u.name,u.admin,s.csrf,s.project FROM sessions s JOIN users u ON u.id=s.user WHERE s.token=? AND s.expires>? AND u.enabled=1', (digest(token or ''), time.time())).fetchone()
            if not r:
                raise LibraryError('请登录', 401)
            return dict(r)

    def projects(self, uid):
        with self.tx() as c:
            return [dict(r, roles=r['roles'].split(','), permissions=sorted(effective(r['roles'].split(',')))) for r in c.execute('SELECT p.id,p.name,m.roles,m.version FROM projects p JOIN members m ON m.project=p.id WHERE m.user=?', (uid,)) if r['roles']]

    def access(self, uid, project):
        with self.tx() as c:
            r = c.execute('SELECT p.*,m.roles FROM projects p JOIN members m ON p.id=m.project WHERE p.id=? AND m.user=?', (project, uid)).fetchone()
            if not r or not r['roles']:
                raise LibraryError('资源不存在', 404)
            grants = r['roles'].split(',')
            return dict(r, roles=grants, permissions=effective(grants))

    @staticmethod
    def validate_permissions(permissions):
        if not isinstance(permissions, list) or any(not isinstance(p, str) for p in permissions):
            raise LibraryError('项目权限无效')
        grants = canonical_grants(permissions)
        if not grants <= ALL:
            raise LibraryError('项目权限无效')
        return grants

    def permission_templates(self):
        with self.tx() as c:
            return [
                dict(row, permissions=sorted(canonical_grants(json.loads(row['permissions']))))
                for row in c.execute('SELECT * FROM permission_templates ORDER BY rowid')
            ]

    def save_permission_template(self, name, permissions, *, template_id=None, version=None):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or name.strip() == '清空':
            raise LibraryError('模板名称需为 1–60 个字符，且不能使用「清空」')
        name = name.strip()
        grants = json.dumps(sorted(self.validate_permissions(permissions)))
        with self.tx() as c:
            try:
                if template_id is None:
                    c.execute('INSERT INTO permission_templates(id,name,permissions) VALUES(?,?,?)',
                              (secrets.token_hex(12), name, grants))
                else:
                    self.check_permission_template(c, template_id, version)
                    c.execute('UPDATE permission_templates SET name=?, permissions=?, version=version+1 WHERE id=?',
                              (name, grants, template_id))
            except sqlite3.IntegrityError as exc:
                raise LibraryError('模板名称已存在', 409) from exc

    @staticmethod
    def check_permission_template(c, template_id, version):
        row = c.execute('SELECT version FROM permission_templates WHERE id=?', (template_id,)).fetchone()
        if row is None:
            raise LibraryError('权限模板不存在，请刷新列表', 404)
        if type(version) is not int or row['version'] != version:
            raise LibraryError('权限模板已变更，请刷新后重试', 409)

    def delete_permission_template(self, template_id, version):
        with self.tx() as c:
            self.check_permission_template(c, template_id, version)
            c.execute('DELETE FROM permission_templates WHERE id=?', (template_id,))

    def project_grants(self, entries, *, versioned=False):
        if not isinstance(entries, list):
            raise LibraryError('项目授权必须为列表')
        grants = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise LibraryError('项目授权无效')
            project = entry.get('project')
            if not isinstance(project, str) or not project or project in grants:
                raise LibraryError('项目无效或重复')
            permissions = self.validate_permissions(entry.get('permissions'))
            version = entry.get('version') if versioned else 0
            if type(version) is not int or version < 0:
                raise LibraryError('项目授权版本无效')
            grants[project] = (permissions, version)
        return grants

    def create_user(self, actor, name, password, project_grants=None):
        if not actor['admin']:
            raise LibraryError('需要系统管理权限', 403)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise LibraryError('账号名无效')
        name = name.strip()
        if name == '本地开发者':
            raise LibraryError('「本地开发者」是系统保留账号名')
        hashed = password_hash(password)
        assignments = self.project_grants([] if project_grants is None else project_grants)
        uid = 'u_' + secrets.token_hex(12)
        with self.tx() as c:
            if c.execute('SELECT 1 FROM users WHERE name=?', (name,)).fetchone():
                raise LibraryError('账号名已存在', 409)
            c.execute('INSERT INTO users(id,name,password) VALUES(?,?,?)', (uid, name, hashed))
            for project, (permissions, version) in assignments.items():
                if not permissions:
                    raise LibraryError('请为授权项目选择权限')
                self.write_membership(c, actor, project, uid, permissions, version)
            self.audit(c, actor['id'], None, 'create-user', uid)
        return {'user_id': uid, 'name': name}

    @staticmethod
    def ordinary_user(c, uid):
        target = c.execute('SELECT id,name,admin FROM users WHERE id=?', (uid,)).fetchone()
        if not target:
            raise LibraryError('账号不存在', 404)
        if target['admin']:
            raise LibraryError('此操作仅适用于普通用户', 409)
        return target

    def reset_user_password(self, actor, uid, password):
        if not actor['admin']:
            raise LibraryError('需要系统管理权限', 403)
        hashed = password_hash(password)
        with self.tx() as c:
            self.ordinary_user(c, uid)
            c.execute('UPDATE users SET password=? WHERE id=?', (hashed, uid))
            c.execute('DELETE FROM sessions WHERE user=?', (uid,))
            self.audit(c, actor['id'], None, 'reset-user-password', uid)

    def delete_user(self, actor, uid):
        if not actor['admin']:
            raise LibraryError('需要系统管理权限', 403)
        with self.tx() as c:
            target = self.ordinary_user(c, uid)
            c.execute('INSERT INTO deleted_users VALUES(?,?)', (uid, target['name']))
            for row in c.execute('SELECT project FROM members WHERE user=? AND roles<>?', (uid, '')):
                self.audit(c, actor['id'], row['project'], 'delete-user', uid)
            c.execute('DELETE FROM sessions WHERE user=?', (uid,))
            c.execute('DELETE FROM members WHERE user=?', (uid,))
            c.execute('DELETE FROM users WHERE id=?', (uid,))
            self.audit(c, actor['id'], None, 'delete-user', uid)

    def member(self, actor, project, uid, roles, version):
        if not actor['admin']:
            raise LibraryError('需要系统管理权限',403)
        if isinstance(roles,list) and all(isinstance(role,str) and role in LEGACY for role in roles):
            grants=set(roles)
        else:
            grants=self.validate_permissions(roles)
        with self.tx() as c:
            if not c.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():
                raise LibraryError('账号不存在',404)
            self.write_membership(c, actor, project, uid, grants, version)

    def update_project_grants(self, actor, uid, entries):
        if not actor['admin']:
            raise LibraryError('需要系统管理权限', 403)
        assignments = self.project_grants(entries, versioned=True)
        with self.tx() as c:
            self.ordinary_user(c, uid)
            for project, (grants, version) in assignments.items():
                self.write_membership(c, actor, project, uid, grants, version)

    def write_membership(self, c, actor, project, uid, grants, version):
        row = c.execute('SELECT name FROM projects WHERE id=?', (project,)).fetchone()
        if not row:
            raise LibraryError('项目不存在', 404)
        current = c.execute('SELECT version FROM members WHERE project=? AND user=?', (project, uid)).fetchone()
        if (current['version'] if current else 0) != version:
            raise LibraryError(f'项目「{row["name"]}」的权限已更新，请关闭后刷新列表再试', 409)
        serialized = ','.join(sorted(grants))
        c.execute('INSERT INTO members VALUES(?,?,?,1) ON CONFLICT(project,user) DO UPDATE SET roles=excluded.roles,version=members.version+1',
                  (project, uid, serialized))
        self.audit(c, actor['id'], project, 'membership', uid, serialized)

    def disable(self, actor, uid, enabled):
        if not actor['admin']:
            raise LibraryError('需要系统管理权限',403)
        with self.tx() as c:
            target=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
            if not target:raise LibraryError('账号不存在',404)
            if not enabled and target['admin']:
                raise LibraryError('不能禁用系统管理员账号', 409)
            c.execute('UPDATE users SET enabled=? WHERE id=?',(int(enabled),uid))
            c.execute('DELETE FROM sessions WHERE user=?',(uid,))
            self.audit(c,actor['id'],None,'enable' if enabled else 'disable',uid)
