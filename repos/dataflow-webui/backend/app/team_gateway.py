"""Same-origin gateway for authenticated LAN and opt-in local development."""
import asyncio
from contextlib import asynccontextmanager
import json
import re
import os
from pathlib import Path
import secrets
import httpx
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from app.services.data_library import LibraryError
from app.services.team_store import TeamStore, digest, password_hash, verify
from app.services.team_permissions import GROUPS, LEGACY, canonical_grants, effective, required_permissions
from app.services.project_workers import Workers
from app.services.development_access import require_local

BACKEND = Path(__file__).resolve().parents[1]
DIST = BACKEND.parent / 'frontend/dist'



def clean_secrets(obj):
    if isinstance(obj,list):return [clean_secrets(v) for v in obj]
    if isinstance(obj,dict):
        if str(obj.get('name','')).lower() in {'api_key','password','secret','token','access_token'}:
            return {k: ('****' if k in {'value','default_value'} and v else clean_secrets(v)) for k,v in obj.items()}
        return {k: ('****' if k.lower() in {'api_key','password','secret','token','access_token'} and v else clean_secrets(v)) for k,v in obj.items()}
    return obj


def policy(path, method, permissions, *, local=False):
    """Fail closed. Adding a route requires updating the audited LAN inventory."""
    inventory=json.loads((BACKEND/'app/team_routes.json').read_text('utf-8'))
    def matches(route):
        pattern=re.sub(r'\{[^}]+\}', '[^/]+', route['path'])
        return re.fullmatch(pattern,path) and (route['method']==method or method=='HEAD' and route['method']=='GET')
    route=next((record for record in inventory if matches(record)),None)
    if route is None:raise LibraryError('团队模式未开放此入口',403)
    grants=required_permissions(route['path'],method)
    if not grants & permissions:raise LibraryError('未获此功能的操作权限',403)
    if route['path']=='/api/v1/team-data/reviews/{bid}/derive' and 'datasets.edit' not in permissions:
        raise LibraryError('整理通过样本需要编辑生成数据集权限',403)
    if route['path'].endswith('/{operation}'):
        operation=path.rsplit('/',1)[1]
        if operation=='reopen' and 'reviews.manage' in permissions:return
        if operation=='release' and 'reviews.manage' in permissions:return
        if operation in {'claim','release','save','submit'} and 'reviews.participate' in permissions:return
        if operation=='revise' and {'reviews.participate','datasets.edit'}<=permissions:return
        raise LibraryError('未获此评测操作的权限',403)
    if local:
        return
    root = path.removeprefix('/api/v1/').split('/')[0]
    if any(part in path for part in ('choose-local','import-local','list_dir','/result-storage/choose','/materials/register','/results/import')) or (root=='datasets' and method=='POST' and path.rstrip('/')=='/api/v1/datasets'):
        raise LibraryError('请使用上传，团队模式不开放任意主机路径',403)


def create_gateway(state=None, workers=None, secure=None, local_mode=None):
    local_mode = local_mode if local_mode is not None else os.environ.get("DATAFLOW_LOCAL_MODE") == "1"
    store=TeamStore(state or os.environ.get('DATAFLOW_TEAM_DIR',BACKEND/'data/collaboration'))
    workers=workers or Workers(store.root)
    secure=secure if secure is not None else os.environ.get('DATAFLOW_COOKIE_SECURE','1')=='1'
    @asynccontextmanager
    async def lifespan(app):
        yield
        await workers.close()
    app=FastAPI(title='DataFlow LAN',docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.store=store
    app.state.workers=workers
    app.state.write_locks={}

    @app.exception_handler(LibraryError)
    async def library_error(request,exc):
        return JSONResponse({'detail':str(exc)},status_code=exc.status)

    @app.middleware('http')
    async def security(request,call_next):
        if local_mode:
            try:
                require_local(request)
            except LibraryError as exc:
                return JSONResponse({'detail':str(exc)},status_code=exc.status)
        # Mutations require an explicit same-origin Origin, including login.
        if request.method not in {'GET','HEAD','OPTIONS'}:
            origin=request.headers.get('origin','')
            expected=str(request.base_url).rstrip('/')
            if origin!=expected:
                return JSONResponse({'detail':'写操作需要同源 Origin'},status_code=403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='same-origin'
        # Review context is an authenticated, same-origin preview. Other responses
        # must remain unavailable to frames.
        review_context=re.fullmatch(r'/api/v1/team-data/reviews/[^/]+/items/[^/]+/context/[^/]+',request.url.path)
        response.headers['X-Frame-Options']='SAMEORIGIN' if review_context else 'DENY'
        if request.url.path.startswith(('/api/','/team/')):response.headers['Cache-Control']='no-store'
        elif request.url.path in {'/', '/index.html'} and response.status_code in {200,304}:
            response.headers['Cache-Control']='no-cache'
        return response

    def actor(request,write=True):
        user=store.identity(request.cookies.get('df_session'))
        if write and request.method not in {'GET','HEAD'} and not secrets.compare_digest(request.headers.get('x-csrf-token',''),user['csrf']):
            raise LibraryError('会话校验失败，请刷新',403)
        return user

    async def object_body(request):
        try:value=await request.json()
        except ValueError as exc:raise LibraryError('JSON 无效',400) from exc
        if not isinstance(value,dict):raise LibraryError('请求必须为 JSON 对象',400)
        return value

    def personal_project(request):
        user = actor(request)
        project = store.access(user['id'], request.headers.get('x-project-id') or user['project'])
        if not set(project['roles']) & {'manage', 'develop'}:
            raise LibraryError('需要项目开发权限', 403)
        return user, project

    @app.post('/team/personal/claim')
    async def claim_personal(request: Request):
        import yaml
        from app.services.personal_execution import PersonalQueue, values
        user, project = personal_project(request)
        queue = PersonalQueue(project['root'])
        body = await object_body(request)
        mode = body.get('mode', 'mock')
        if mode not in {'mock', 'real'}:
            raise LibraryError('执行模式无效', 400)
        job = queue.claim(user['id'], mode)
        if job:
            task_id = job.get('task_id')
            if task_id:
                task_file = Path(project['root']) / 'data/task_registry.json'
                tasks = json.loads(task_file.read_text('utf-8')).get('tasks', {}) if task_file.exists() else {}
                task = tasks.get(task_id, {})
                if task.get('status') not in {'queued', 'running'}:
                    queue.complete(user['id'], job['id'], job['lease'], {'error': True})
                    return {'job': None}
            # Credentials are delivered only to their owner over the existing login.
            registry = Path(project['root']) / 'data/serving_registry.yaml'
            records = yaml.safe_load(registry.read_text('utf-8')) or {}
            info = records.get(job['serving'], {})
            if info.get('owner') != user['id'] or values(info).get('execution_location') != 'personal':
                queue.complete(user['id'], job['id'], job['lease'], {'error': True})
                raise LibraryError('个人 Serving 已删除或执行位置已变更', 409)
            config = values(info)
            key = config.get('api_key') or os.environ.get(config.get('key_name_of_api_key') or '', '')
            import hashlib
            fingerprint = hashlib.sha256(('Bearer '+key).encode()).hexdigest()
            if (config.get('personal_api_mode', 'mock') != mode
                    or config.get('api_url') != job.get('url')
                    or (mode == 'real' and not secrets.compare_digest(fingerprint, job.get('credential_fingerprint', '')))):
                queue.complete(user['id'], job['id'], job['lease'], {'error': True})
                raise LibraryError('Serving 已变更，请重新提交任务', 409)
            job.pop('credential_fingerprint', None)
            job['api_key'] = key if mode == 'real' else ''
        return {'job': job}

    @app.post('/team/personal/result')
    async def finish_personal(request: Request):
        from app.services.personal_execution import PersonalQueue
        user, project = personal_project(request)
        body = await object_body(request)
        try:
            PersonalQueue(project['root']).complete(user['id'], body.get('id'), str(body.get('lease', '')), body.get('result', {}))
        except (ValueError, TypeError) as exc:
            raise LibraryError(str(exc), 409) from exc
        return {'ok': True}

    @app.get('/team/status')
    def status():
        return {'mode': 'lan', 'initialized': store.is_initialized(), 'local': local_mode}

    @app.post('/team/login')
    async def login(request:Request):
        body=await object_body(request)
        token,csrf=store.login(body.get('name'),body.get('password'),request.client.host)
        result=JSONResponse({'csrf':csrf})
        result.set_cookie('df_session',token,httponly=True,secure=secure,samesite='strict',max_age=43200)
        return result

    @app.get('/team/me')
    def me(request:Request):
        user=actor(request)
        return dict(user, projects=store.projects(user['id']), permission_groups=GROUPS)

    @app.post('/team/logout')
    def logout(request:Request):
        user=actor(request)
        with store.tx() as c:
            c.execute('DELETE FROM sessions WHERE token=?',(digest(request.cookies.get('df_session','')),))
            store.audit(c,user['id'],user['project'],'logout')
        response=JSONResponse({'ok':True});response.delete_cookie('df_session');return response

    @app.post('/team/password')
    async def password(request:Request):
        user=actor(request);body=await object_body(request);hashed=password_hash(body.get('password'))
        with store.tx() as c:
            old=c.execute('SELECT password FROM users WHERE id=?',(user['id'],)).fetchone()[0]
            if not verify(body.get('current'),old):raise LibraryError('当前密码无效',400)
            c.execute('UPDATE users SET password=? WHERE id=?',(hashed,user['id']))
            c.execute('DELETE FROM sessions WHERE user=?',(user['id'],))
            store.audit(c,user['id'],None,'change-password')
        return {'ok':True}

    @app.post('/team/project')
    async def select_project(request:Request):
        user=actor(request);body=await object_body(request);project=store.access(user['id'],body.get('project'))
        with store.tx() as c:c.execute('UPDATE sessions SET project=? WHERE token=?',(project['id'],digest(request.cookies.get('df_session',''))))
        return {'ok':True}

    @app.post('/team/projects')
    async def create_project(request:Request):
        user=actor(request)
        if not user['admin']:raise LibraryError('需要系统管理权限',403)
        body=await object_body(request);name=body.get('name','').strip()
        if not name or len(name)>120:raise LibraryError('项目名称无效')
        pid='p_'+secrets.token_hex(12);root=store.root/'projects'/pid;root.mkdir(parents=True,mode=0o700)
        with store.tx() as c:
            c.execute('INSERT INTO projects VALUES(?,?,?)',(pid,name,str(root)))
            c.execute('INSERT INTO members(project,user,roles) VALUES(?,?,?)',(pid,user['id'],'manage,develop,review'))
            store.audit(c,user['id'],pid,'create-project',pid)
        return {'id':pid,'name':name}

    @app.get('/team/admin/projects')
    def admin_projects(request:Request):
        user=actor(request)
        if not user['admin']:raise LibraryError('需要系统管理权限',403)
        with store.tx() as c:return [dict(r) for r in c.execute('SELECT id,name FROM projects')]

    @app.post('/team/admin/projects/{pid}/enter')
    def admin_enter(pid:str,request:Request):
        user=actor(request)
        if not user['admin']:raise LibraryError('需要系统管理权限',403)
        with store.tx() as c:
            if not c.execute('SELECT 1 FROM projects WHERE id=?',(pid,)).fetchone():raise LibraryError('项目不存在',404)
            c.execute("INSERT INTO members(project,user,roles) VALUES(?,?,'manage,develop,review') ON CONFLICT(project,user) DO UPDATE SET roles=excluded.roles,version=members.version+1",(pid,user['id']))
            c.execute('UPDATE sessions SET project=? WHERE token=?',(pid,digest(request.cookies.get('df_session',''))))
            store.audit(c,user['id'],pid,'system-admin-enter',pid)
        return {'ok':True}

    @app.get('/team/users')
    def users(request:Request):
        user=actor(request)
        if not user['admin']:raise LibraryError('需要系统管理权限',403)
        with store.tx() as c:
            return [
                dict(row, protected=bool(row['admin']))
                for row in c.execute("""SELECT id,name,admin,enabled,
                    (password='unusable') AS needs_password FROM users""")
            ]

    def permission_catalog():
        entries = store.permission_templates()
        return {'groups': GROUPS, 'templates': {entry['name']: entry['permissions'] for entry in entries},
                'template_entries': entries}

    @app.get('/team/permissions')
    def permissions(request:Request):
        if not actor(request)['admin']:raise LibraryError('需要系统管理权限',403)
        return permission_catalog()

    @app.post('/team/permissions/templates')
    async def create_permission_template(request:Request):
        if not actor(request)['admin']:raise LibraryError('需要系统管理权限',403)
        body = await object_body(request)
        store.save_permission_template(body.get('name'), body.get('permissions'))
        return permission_catalog()

    @app.put('/team/permissions/templates/{template_id}')
    async def update_permission_template(request:Request, template_id:str):
        if not actor(request)['admin']:raise LibraryError('需要系统管理权限',403)
        body = await object_body(request)
        store.save_permission_template(body.get('name'), body.get('permissions'),
                                       template_id=template_id, version=body.get('version'))
        return permission_catalog()

    @app.delete('/team/permissions/templates/{template_id}')
    def delete_permission_template(request:Request, template_id:str, version:int):
        if not actor(request)['admin']:raise LibraryError('需要系统管理权限',403)
        store.delete_permission_template(template_id, version)
        return permission_catalog()

    @app.post('/team/users', status_code=201)
    async def create_user(request:Request):
        user = actor(request)
        if not user['admin']:
            raise LibraryError('需要系统管理权限', 403)
        body = await object_body(request)
        if body.get('admin', False) is not False:
            raise LibraryError('只能创建普通用户')
        return store.create_user(user, body.get('name'), body.get('password'), body.get('project_grants'))

    @app.put('/team/users/{uid}/password')
    async def reset_user_password(uid:str, request:Request):
        user = actor(request)
        body = await object_body(request)
        store.reset_user_password(user, uid, body.get('password'))
        return {'ok':True}

    @app.delete('/team/users/{uid}')
    def delete_user(uid:str, request:Request):
        store.delete_user(actor(request), uid)
        return {'ok':True}

    @app.put('/team/users/{uid}/project-grants')
    async def update_project_grants(uid:str,request:Request):
        user=actor(request)
        body=await object_body(request)
        store.update_project_grants(user,uid,body.get('project_grants'))
        return {'ok':True}

    @app.post('/team/users/{uid}/enabled')
    async def enabled(uid:str,request:Request):
        user=actor(request);body=await object_body(request)
        if not isinstance(body.get('enabled'),bool):raise LibraryError('状态无效')
        store.disable(user,uid,body['enabled']);return {'ok':True}

    @app.get('/team/projects/{pid}/reviewers')
    def eligible_reviewers(pid:str,request:Request):
        user=actor(request);project=store.access(user['id'],pid)
        if 'reviews.manage' not in project['permissions']:raise LibraryError('需要管理评测批次与分配任务权限',403)
        with store.tx() as c:
            return [{'id':r['id'],'name':r['name']} for r in c.execute('SELECT u.id,u.name,m.roles FROM users u JOIN members m ON m.user=u.id WHERE m.project=? AND u.enabled=1',(pid,)) if 'reviews.participate' in effective(r['roles'].split(','))]

    @app.get('/team/projects/{pid}/members')
    def members(pid:str,request:Request):
        if not actor(request)['admin']:raise LibraryError('需要系统管理权限',403)
        with store.tx() as c:
            members=[]
            for row in c.execute('SELECT m.user,u.name,m.roles,m.version FROM members m JOIN users u ON u.id=m.user WHERE project=?',(pid,)):
                stored=set(filter(None,row['roles'].split(',')))
                grants=effective(stored) if stored & LEGACY else canonical_grants(stored)
                members.append({'user':row['user'],'name':row['name'],'version':row['version'],
                                'permissions':sorted(grants),'effective_permissions':sorted(effective(grants))})
            return members

    @app.put('/team/projects/{pid}/members/{uid}')
    async def member(pid:str,uid:str,request:Request):
        user=actor(request);body=await object_body(request)
        grants=store.validate_permissions(body['permissions']) if 'permissions' in body else body.get('roles')
        store.member(user,pid,uid,sorted(grants) if isinstance(grants,set) else grants,body.get('version'));return {'ok':True}

    @app.get('/team/audit')
    def audit(request:Request,project:str):
        user=actor(request);p=store.access(user['id'],project)
        if 'project.audit' not in p['permissions']:raise LibraryError('需要查看项目审计权限',403)
        with store.tx() as c:
            return [dict(row) for row in c.execute("""
                SELECT audit.*, COALESCE(actor_user.name, old_actor.name, audit.actor) AS actor_name,
                       COALESCE(object_user.name, old_object.name, audit.object) AS object_name
                FROM audit
                LEFT JOIN users actor_user ON actor_user.id = audit.actor
                LEFT JOIN deleted_users old_actor ON old_actor.id = audit.actor
                LEFT JOIN users object_user ON object_user.id = audit.object
                LEFT JOIN deleted_users old_object ON old_object.id = audit.object
                WHERE audit.project = ? ORDER BY audit.id DESC LIMIT 200
            """, (project,))]

    @app.api_route('/api/v1/preferences/',methods=['GET','POST'])
    async def preferences(request:Request):
        user=actor(request)
        with store.tx() as c:
            if request.method=='POST':
                body=await object_body(request);body={k:body[k] for k in ('language','theme') if k in body}
                c.execute('UPDATE users SET preferences=? WHERE id=?',(json.dumps(body),user['id']))
            row=c.execute('SELECT preferences FROM users WHERE id=?',(user['id'],)).fetchone()
            return {'code':200,'data':json.loads(row[0])}

    @app.api_route('/api/{rest:path}',methods=['GET','HEAD','POST','PUT','PATCH','DELETE'])
    async def proxy(rest:str,request:Request):
        user=actor(request);pid=request.headers.get('x-project-id') or user['project']
        if not pid:raise LibraryError('请选择项目',400)
        project=store.access(user['id'],pid)
        permissions=project['permissions']
        serving_write = request.url.path.startswith('/api/v1/serving/') and request.method not in {'GET', 'HEAD'}
        # Legacy developers could manage and test their own personal Serving.
        legacy_personal_serving = serving_write and 'develop' in project['roles'] and 'manage' not in project['roles']
        if legacy_personal_serving:
            permissions = permissions | {'models.manage', 'models.call'}
        policy(request.url.path,request.method,permissions,local=local_mode)
        body=await request.body()
        payload = {}
        default_storage_only = (request.url.path == '/api/v1/tasks/result-storage/check'
                                and 'project.storage' not in permissions)
        # Host paths may only be referenced if they are managed by this project.
        if body and (default_storage_only or 'application/json' in request.headers.get('content-type','')):
            try:payload=json.loads(body)
            except ValueError:raise LibraryError('JSON 无效')
            if default_storage_only and isinstance(payload, dict) and payload.get('output_root') is not None:
                raise LibraryError('当前权限只能检查项目默认结果目录', 403)
            def check_paths(value):
                if isinstance(value,dict):
                    for key,v in value.items():
                        if key in {'path','root','output_dir','output_root','output_path','file_path','local_path','working_dir','result_path'} and isinstance(v,str) and v:
                            path=Path(v).expanduser().resolve()
                            if not path.is_relative_to(Path(project['root']).resolve()):
                                raise LibraryError('路径必须属于当前项目受管目录，请使用上传',403)
                        check_paths(v)
                elif isinstance(value,list):
                    for v in value:check_paths(v)
            if not local_mode:
                check_paths(payload)
        if request.method=='POST':
            if request.url.path=='/api/v1/team-data/reviews':
                reviewers = payload.get('reviewers', []) if isinstance(payload, dict) else []
            elif re.fullmatch(r'/api/v1/team-data/reviews/[^/]+/assign', request.url.path):
                plan = payload if isinstance(payload, dict) else {}
                if 'item_id' in plan:
                    assignments = [plan]
                else:
                    assignments = plan.get('allocations', [])
                if not isinstance(assignments, list) or any(not isinstance(entry, dict) for entry in assignments):
                    raise LibraryError('分配计划无效')
                reviewers = [entry.get('reviewer') for entry in assignments]
            else:
                reviewers = []
            if not isinstance(reviewers, list) or any(not isinstance(uid, str) or not uid for uid in reviewers):
                raise LibraryError('评测成员无效')
            if reviewers:
                # Use active project memberships, including an explicit enabled check.
                with store.tx() as c:
                    eligible = {r['id']: r['name'] for r in c.execute(
                        'SELECT u.id,u.name,m.roles FROM users u JOIN members m ON m.user=u.id WHERE m.project=? AND u.enabled=1',
                        (pid,)
                    ) if 'reviews.participate' in effective(r['roles'].split(','))}
                if any(uid not in eligible for uid in reviewers):
                    raise LibraryError('评测成员未获当前项目评测权限或账号不可用',400)
                if request.url.path.endswith('/assign'):
                    payload['reviewer_names'] = {uid: eligible[uid] for uid in reviewers}
                    body = json.dumps(payload).encode()

        if serving_write and 'manage' not in project['roles']:
            import yaml
            from app.services.personal_execution import values, personal
            registry_path = Path(project['root']) / 'data/serving_registry.yaml'
            records = yaml.safe_load(registry_path.read_text('utf-8')) or {} if registry_path.exists() else {}
            sid = request.url.path.removeprefix('/api/v1/serving/').split('/')[0]
            existing = records.get(sid)
            if existing and personal(existing) and existing.get('owner') != user['id']:
                raise LibraryError('只能修改或测试自己的个人 Serving', 403)
            proposed = values(existing or {})
            submitted = payload if isinstance(payload, list) else payload.get('params', [])
            if isinstance(submitted, list):
                proposed.update({p['name']: p.get('value') for p in submitted if isinstance(p, dict) and 'name' in p})
            if legacy_personal_serving and ((existing and not personal(existing)) or proposed.get('execution_location') != 'personal'):
                raise LibraryError('服务器 Serving 需要项目管理权限', 403)
        headers={k:v for k,v in request.headers.items() if k.lower() in {'content-type','accept','if-match'}}
        worker_roles=['team-grants']
        if 'reviews.manage' in permissions:
            worker_roles.append('develop')
        if 'reviews.participate' in permissions:
            worker_roles.append('review')
        worker_roles.extend(sorted(permissions & {'datasets.export','reviews.export'}))
        headers.update({'x-team-user':user['id'],'x-team-roles':','.join(worker_roles)})
        # Serialize gateway writes per project; workers retain their own file/DB locks.
        async with app.state.write_locks.setdefault(pid,asyncio.Lock()):
            versioned = not request.url.path.startswith('/api/v1/team-data/')
            with store.tx() as c:
                row=c.execute("SELECT version FROM versions WHERE project=? AND object='*'",(pid,)).fetchone()
                version=row[0] if row else 0
            if versioned and request.method not in {'GET','HEAD'} and request.headers.get('if-match') != str(version):
                raise LibraryError('内容已更新，请刷新后保留并重新提交编辑',409)
            client=await workers.client(project)
            async with client:
                try:
                    response=await client.request(request.method,request.url.path,params=request.query_params,content=body,headers=headers)
                except httpx.TimeoutException as exc:
                    raise LibraryError('项目服务响应超时。操作可能仍在后台完成，请刷新列表确认后再重试。',504) from exc
            effective_status=response.status_code
            if 'application/json' in response.headers.get('content-type',''):
                result=response.json()
                if isinstance(result,dict) and result.get('success') is False:
                    effective_status=int((result.get('meta') or {}).get('http_status') or 400)
            if versioned and request.method not in {'GET','HEAD'} and effective_status<400:
                version+=1
                with store.tx() as c:c.execute("INSERT INTO versions VALUES(?,'*',?) ON CONFLICT(project,object) DO UPDATE SET version=excluded.version",(pid,version))
        output=response.content
        # Scrub actual configured key values even when legacy errors embed them in text.
        known=[]
        try:
            import yaml
            configured=yaml.safe_load((Path(project['root'])/'data/serving_registry.yaml').read_text('utf-8')) or {}
            for serving in configured.values():
                for param in serving.get('params',[]):
                    if param.get('name') in {'api_key','password','secret','access_token'}:
                        known.extend(v for v in (param.get('value'),param.get('default_value')) if isinstance(v,str) and len(v)>=8)
        except (OSError,ValueError,AttributeError):pass
        response_headers={k:v for k,v in response.headers.items() if k.lower() in {'content-type','content-disposition','etag','x-resource-version'}}
        response_headers['X-Resource-Version']=str(version)
        if 'application/json' in response.headers.get('content-type',''):
            try:output=json.dumps(clean_secrets(response.json()),ensure_ascii=False).encode()
            except ValueError:pass
            for secret in known:output=output.replace(secret.encode(),b'****')
        if request.method not in {'GET','HEAD'}:
            with store.tx() as c:store.audit(c,user['id'],pid,request.method,request.url.path,str(effective_status))
        return Response(output,status_code=effective_status,headers=response_headers)

    @app.api_route('/mcp{rest:path}',methods=['GET','POST','DELETE'])
    async def no_mcp(rest:str):
        raise LibraryError('团队模式未开放 MCP',403)

    @app.websocket('/{rest:path}')
    async def no_websocket(websocket: WebSocket,rest):
        await websocket.close(code=1008)

    if DIST.exists():app.mount('/',StaticFiles(directory=DIST,html=True),name='ui')
    return app

app=create_gateway()
