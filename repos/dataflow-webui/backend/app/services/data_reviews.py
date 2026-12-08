"""Single-reviewer batches over immutable sample revisions, in the dataset transaction."""
import copy
import json
import random
import uuid
from contextlib import nullcontext
from app.services.data_library import LibraryError, _json_bytes, _hash, _now
from app.services.dataset_persistence import checkpoint
from app.services.training_lifecycle import TrainingLifecycle

DEFAULT_TEMPLATE={'dimensions':[{'id':k,'name':n,'required':True} for k,n in [('correctness','正确性'),('support','来源支持'),('usability','表达与可用性')]],'tags':['事实错误','缺少依据','答非所问','格式错误','重复','图片不匹配','其他']}


def revision(row):return _hash(_json_bytes(row))


class DataReviews:
    def __init__(self,library,tasks=None):
        self.lib=library;self.db=library.db;self.tasks=tasks
        with self.db.reading() as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='review_context'").fetchone():return
        with self.db.transaction() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS sample_revisions(sample_id TEXT, revision TEXT, payload TEXT NOT NULL,
              parent TEXT, reason TEXT, actor TEXT, created TEXT, PRIMARY KEY(sample_id,revision));
            CREATE TABLE IF NOT EXISTS review_batches(id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS review_items(id TEXT PRIMARY KEY, batch TEXT NOT NULL REFERENCES review_batches(id),
              sample_id TEXT NOT NULL, revision TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(batch,sample_id,revision));
            CREATE INDEX IF NOT EXISTS review_batch_items ON review_items(batch);
            CREATE TABLE IF NOT EXISTS review_context(id TEXT PRIMARY KEY, batch TEXT NOT NULL, item TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS data_exports(id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL, payload TEXT NOT NULL);
            ''')

    def remember(self,c,sid,row,parent=None,reason=None,actor=None):
        rev=revision(row)
        c.execute('INSERT OR IGNORE INTO sample_revisions VALUES(?,?,?,?,?,?,?)',(sid,rev,self.db.encode(row),parent,reason,actor,_now()))
        return rev

    def snapshot(self,source,kind='draft'):
        if kind=='draft':
            rec=self.lib._get('drafts',source);TrainingLifecycle(self.lib)._members(rec)
            return copy.deepcopy(rec)
        if kind!='release':raise LibraryError('来源类型无效')
        lifecycle=TrainingLifecycle(self.lib);path=lifecycle.download(source,'jsonl');meta=self.db.get('releases',source)
        rows=meta.get('snapshot_rows') or [json.loads(s) for s in path.read_text('utf-8').splitlines() if s.strip()]
        bindings=meta.get('snapshot_media_bindings') or {v['path']:v['material_id'] for v in meta.get('media',{}).values()}
        return dict(meta,rows=rows,media_bindings=bindings)

    def create(self,body,actor):
        key=body.get('request_id')
        if not isinstance(key,str) or not 1<=len(key)<=200:raise LibraryError('需要幂等请求标识')
        with self.lib._writing():
            with self.db.transaction() as c:
                existing=c.execute('SELECT id,payload FROM review_batches WHERE request_key=?',(actor+':'+key,)).fetchone()
                if existing:return json.loads(existing[1])
                kind=body.get('kind','draft');rec=self.snapshot(body.get('source'),kind)
                rows=rec['rows'];ids=rec['sample_ids']
                if not rows:raise LibraryError('空数据集不能发起评测')
                count=body.get('count',len(rows));seed=body.get('seed',0)
                if type(count) is not int or not 1<=count<=len(rows):raise LibraryError('抽样数量超出可选范围')
                if not isinstance(seed,(str,int)):raise LibraryError('抽样种子无效')
                assignment_mode=body.get('assignment_mode','claim')
                if assignment_mode not in ('claim','assigned'):
                    raise LibraryError('评测分配方式无效')
                reviewers=body.get('reviewers',[])
                if not isinstance(reviewers,list) or any(not isinstance(x,str) or not x for x in reviewers) or (assignment_mode=='claim' and not reviewers):
                    raise LibraryError('请选择允许评测人员')
                if assignment_mode=='assigned':
                    reviewers=[]
                scoring_mode=body.get('scoring_mode','detailed')
                if scoring_mode=='quick':
                    template={'dimensions':[], 'tags':list(DEFAULT_TEMPLATE['tags'])}
                    if rec.get('training_type')=='dpo':
                        template['tags'].insert(-1,'偏好顺序有误')
                elif scoring_mode=='detailed':
                    template=copy.deepcopy(body.get('template') or DEFAULT_TEMPLATE)
                    dims=template.get('dimensions',[])
                    if not dims or any(not isinstance(d.get('id'),str) or not isinstance(d.get('name'),str) for d in dims) or len({d['id'] for d in dims})!=len(dims):raise LibraryError('评分模板无效')
                    if not isinstance(template.get('tags'),list):raise LibraryError('问题标签模板无效')
                else:
                    raise LibraryError('评测方式无效')
                positions=list(range(len(rows))) if count==len(rows) else sorted(random.Random(seed).sample(range(len(rows)),count))
                bid='review_'+uuid.uuid4().hex
                batch={'id':bid,'source':rec['id'],'draft_id':rec.get('draft_id',rec['id']),'kind':kind,'name':body.get('name') or rec['name']+' · 人工评测','total_available':len(rows),'count':count,'seed':seed,'sampled':count<len(rows),'template':template,'reviewers':list(dict.fromkeys(reviewers)),'created_by':actor,'created_at':_now(),'status':'in_progress','version':1,'media_bindings':rec.get('media_bindings',{}),'modality':rec['modality'],'training_type':rec.get('training_type','sft')}
                if assignment_mode=='assigned':
                    batch['assignment_mode']='assigned'
                if scoring_mode=='quick':
                    batch['scoring_mode']='quick'
                c.execute('INSERT INTO review_batches VALUES(?,?,?)',(bid,actor+':'+key,self.db.encode(batch)))
                task_cache={}
                for position in positions:
                    sid=ids[position];rev=self.remember(c,sid,rows[position]);item={'id':'item_'+uuid.uuid4().hex,'batch':bid,'sample_id':sid,'revision':rev,'original_revision':rev,'row':rows[position],'original_row':rows[position],'sources':rec.get('sample_sources',{}).get(sid,[]),'source_missing':not rec.get('sample_sources',{}).get(sid),'status':'pending','owner':None,'version':1,'saved':{},'decision':None,'history':[],'skipped':False}
                    item['context']=[]
                    context_seen=set()
                    for source in item['sources']:
                        task_id=source.get('task_id')
                        if task_id not in task_cache:
                            task_cache[task_id]=self.tasks.get(task_id) if self.tasks and task_id else None
                        task=task_cache[task_id]
                        frozen=(task or {}).get('pipeline_config',{}).get('execution_options',{}).get('input_snapshot',{})
                        entries=frozen.get('materials') or ([frozen] if frozen.get('path') else [])
                        for entry in entries:
                            path=entry.get('path');sha=entry.get('sha256')
                            if not path or not sha or (path,sha) in context_seen:continue
                            context_seen.add((path,sha));cid='context_'+uuid.uuid4().hex
                            from pathlib import Path
                            name=entry.get('source_name') or Path(path).name
                            c.execute('INSERT INTO review_context VALUES(?,?,?,?,?,?)',(cid,bid,item['id'],path,sha,name))
                            item['context'].append({'id':cid,'name':name,'sha256':sha})
                    item['source_missing'] = not item['context'] and not bool(batch['media_bindings'])
                    c.execute('INSERT INTO review_items VALUES(?,?,?,?,?)',(item['id'],bid,sid,rev,self.db.encode(item)))
                return batch

    def _batch(self,c,bid,actor,roles):
        row=c.execute('SELECT payload FROM review_batches WHERE id=?',(bid,)).fetchone()
        if not row:raise LibraryError('评测批次不存在',404)
        batch=json.loads(row[0])
        if self._review_scope(batch,actor,roles) is None:raise LibraryError('评测批次不存在',404)
        return batch

    @staticmethod
    def _review_scope(batch,actor,roles):
        assigned=batch.get('assignment_mode')=='assigned'
        if set(roles)&{'manage','develop'}:
            return 'all'
        if actor in batch['reviewers']:
            if not assigned:
                return 'all'
            if 'review' in roles:
                return 'mine'
        return None

    def list(self,actor,roles):
        with self.db.reading() as c:
            batches=[json.loads(r[0]) for r in c.execute('SELECT payload FROM review_batches ORDER BY rowid DESC')]
            result=[]
            for batch in batches:
                scope=self._review_scope(batch,actor,roles)
                if scope is None:
                    continue
                review=self._summarize_batch(
                    c,batch,include=False,owner=actor if scope=='mine' else None,
                    include_progress=batch.get('assignment_mode')=='assigned' and bool(set(roles)&{'manage','develop'}),
                )
                if scope=='all' or review['summary']['total']:
                    result.append(review)
            return result

    def detail(self,bid,actor,roles,include=True):
        with self.db.reading() as c:
            batch=self._batch(c,bid,actor,roles)
            mine=self._review_scope(batch,actor,roles)=='mine'
            result=self._summarize_batch(
                c,batch,include,owner=actor if mine else None,
                include_progress=bool(set(roles)&{'manage','develop'}),
            )
            if mine and not result['summary']['total']:
                raise LibraryError('评测批次不存在',404)
            return result

    @staticmethod
    def _summarize_batch(c,batch,include,owner=None,include_progress=False):
        where=' FROM review_items WHERE batch=?'
        args=[batch['id']]
        if owner is not None:
            where+=" AND json_extract(payload, '$.owner')=?"
            args.append(owner)
        if include:
            query='SELECT payload'+where+' ORDER BY rowid'
        else:
            query="""SELECT json_object(
                'status', json_extract(payload, '$.status'),
                'skipped', json_extract(payload, '$.skipped'),
                'decision', json_extract(payload, '$.decision'),
                'owner', json_extract(payload, '$.owner')
            )"""+where
        rows=c.execute(query,args)
        items=[json.loads(row[0]) for row in rows]
        submitted=[i for i in items if i['status']=='submitted']
        summary={'total':len(items),'submitted':len(submitted),'pending':len(items)-len(submitted),'pass':sum(i['decision']['conclusion']=='pass' for i in submitted),'needs_changes':sum(i['decision']['conclusion']=='needs_changes' for i in submitted),'reject':sum(i['decision']['conclusion']=='reject' for i in submitted),'skipped':sum(i['skipped'] for i in items),'unjudgeable':sum(any(isinstance(v,dict) for v in i['decision']['scores'].values()) for i in submitted)}
        summary['completion_rate']=len(submitted)/len(items) if items else None
        summary['pass_rate']=summary['pass']/len(submitted) if submitted else None
        summary['dimensions']={d['id']:{str(n):sum(i['decision']['scores'].get(d['id'])==n for i in submitted) for n in range(1,6)} for d in batch['template']['dimensions']}
        summary['tags']={tag:sum(tag in i['decision'].get('tags',[]) for i in submitted) for tag in batch['template']['tags']}
        result=dict(batch,summary=summary)
        if owner is not None:
            result.update(count=summary['total'],total_available=summary['total'],reviewers=[owner])
            result.pop('assignee_names',None)
        if include_progress:
            progress={}
            names=batch.get('assignee_names',{})
            for item in items:
                uid=item.get('owner')
                if not uid:
                    continue
                stats=progress.setdefault(uid,{'reviewer':uid,'name':names.get(uid,uid),'assigned':0,'submitted':0})
                stats['assigned']+=1
                stats['submitted']+=item['status']=='submitted'
            result['assignment']={'unassigned':summary['total']-sum(p['assigned'] for p in progress.values()),'progress':list(progress.values())}
        if include:result['items']=[DataReviews._participant_item(item) for item in items] if owner is not None else items
        return result

    @staticmethod
    def _participant_item(item):
        return dict(item,history=[
            {key:value for key,value in entry.items() if key!='saved'}
            if 'assigned_by' in entry else entry for entry in item.get('history',[])
        ])

    def _validate_decision(self,batch,body):
        scores=body.get('scores',{});conclusion=body.get('conclusion');comment=body.get('comment','');tags=body.get('tags',[])
        if conclusion not in {'pass','needs_changes','reject'}:raise LibraryError('请选择明确的最终结论')
        if not isinstance(comment,str) or not isinstance(tags,list) or set(tags)-set(batch['template']['tags']):raise LibraryError('评语或标签无效')
        quick=batch.get('scoring_mode')=='quick' or body.get('scoring_mode')=='quick'
        if quick:
            if conclusion!='pass' and not tags and batch['template']['tags']:
                raise LibraryError('请选择至少一个问题标签')
            if ('其他' in tags or (conclusion!='pass' and not tags)) and not comment.strip():
                raise LibraryError('此结论或标签需要评语')
            if scores:
                raise LibraryError('精简评测无需填写分项评分')
            return {'scores':{},'conclusion':conclusion,'comment':comment,'tags':tags}
        if (conclusion!='pass' or '其他' in tags) and not comment.strip():raise LibraryError('此结论或标签需要评语')
        if set(scores)-{d['id'] for d in batch['template']['dimensions']}:raise LibraryError('评分维度不属于模板')
        for dim in batch['template']['dimensions']:
            value=scores.get(dim['id'])
            if value is None and not dim.get('required',True):continue
            if type(value) is int and 1<=value<=5:continue
            if isinstance(value,dict) and isinstance(value.get('unknown'),str) and value['unknown'].strip():
                if conclusion=='pass':raise LibraryError('必评维度无法判断时不能直接通过')
                continue
            raise LibraryError('所有必评维度需要 1–5 整数或无法判断原因')
        return {'scores':scores,'conclusion':conclusion,'comment':comment,'tags':tags}

    def assign(self,bid,plan,actor,roles):
        if not set(roles)&{'manage','develop'}:
            raise LibraryError('需要管理评测批次与分配任务权限',403)
        # Assignments only change SQLite rows, so they can commit while an
        # online backup is compressing dataset files. Schedule a fresh snapshot.
        with self.db.transaction() as c:
            batch=self._batch(c,bid,actor,roles)
            if batch.get('assignment_mode')!='assigned' or batch['status']!='in_progress':
                raise LibraryError('当前批次不能分配任务',409)
            if 'item_id' in plan:
                self._reassign(c,batch,plan,actor)
                counts={plan['reviewer']:1}
            else:
                if batch['version']!=plan.get('version'):
                    raise LibraryError('批次已更新，请刷新后重新分配',409)
                counts=self._allocate(c,batch,plan.get('allocations'),actor)
            batch['reviewers']=list(dict.fromkeys([*batch['reviewers'],*counts]))
            names=plan.get('reviewer_names',{})
            if isinstance(names,dict):
                batch.setdefault('assignee_names',{}).update({
                    uid:names[uid] for uid in counts if isinstance(names.get(uid),str)
                })
            batch['version']+=1
            c.execute('UPDATE review_batches SET payload=? WHERE id=?',(self.db.encode(batch),bid))
        checkpoint(self.lib.root.parent)
        return {'assigned':sum(counts.values())}

    def _allocate(self,c,batch,allocations,actor):
        if not isinstance(allocations,list) or not allocations:
            raise LibraryError('请选择评测人员并填写分配数量')
        counts={}
        for entry in allocations:
            if not isinstance(entry,dict):
                raise LibraryError('分配计划无效')
            reviewer,count=entry.get('reviewer'),entry.get('count')
            if not isinstance(reviewer,str) or not reviewer or reviewer in counts or type(count) is not int or count<1:
                raise LibraryError('评测人员不能重复，分配数量须为正整数')
            counts[reviewer]=count
        total=sum(counts.values())
        if total>batch['count']:
            raise LibraryError('分配数量超出待分配样本数',409)
        rows=c.execute("SELECT payload FROM review_items WHERE batch=? AND json_extract(payload,'$.status')='pending' ORDER BY rowid LIMIT ?",(batch['id'],total)).fetchall()
        if len(rows)!=total:
            raise LibraryError('分配数量超出待分配样本数，请刷新',409)
        items=iter(rows)
        for reviewer,count in counts.items():
            for _ in range(count):
                self._assign_item(c,json.loads(next(items)[0]),reviewer,actor,'')
        return counts

    def _reassign(self,c,batch,plan,actor):
        reviewer,reason=plan.get('reviewer'),plan.get('reason')
        if not isinstance(reviewer,str) or not reviewer or not isinstance(reason,str) or not reason.strip():
            raise LibraryError('请选择新的评测员并填写改派原因')
        row=c.execute('SELECT payload FROM review_items WHERE id=? AND batch=?',(plan['item_id'],batch['id'])).fetchone()
        if not row:
            raise LibraryError('评测项不存在',404)
        item=json.loads(row[0])
        if item['version']!=plan.get('version') or item['status']!='claimed':
            raise LibraryError('评测项状态已变化，请刷新后再改派',409)
        if item['owner']==reviewer:
            raise LibraryError('请选择不同的评测员')
        self._assign_item(c,item,reviewer,actor,reason.strip())

    def _assign_item(self,c,item,reviewer,actor,reason):
        item['history'].append({
            'assigned_by':actor,'assigned_to':reviewer,'previous_owner':item['owner'],
            'reason':reason,'saved':item.get('saved') or {},'time':_now()
        })
        item.update(status='claimed',owner=reviewer,saved={},skipped=False,version=item['version']+1)
        c.execute('UPDATE review_items SET payload=? WHERE id=?',(self.db.encode(item),item['id']))

    def claim_many(self,bid,count,actor,roles):
        if type(count) is not int or not 1<=count<=10000:raise LibraryError('领取数量需为 1–10000 的整数')
        with self.lib._writing():
            with self.db.transaction() as c:
                b=self._batch(c,bid,actor,roles)
                if b.get('assignment_mode')=='assigned':raise LibraryError('该批次由管理人员分配',409)
                if 'review' not in roles or actor not in b['reviewers']:raise LibraryError('未获此批次评测权限',403)
                if b['status']!='in_progress':raise LibraryError('批次已关闭或完成',409)
                claimed=[]
                for row in c.execute('SELECT id,payload FROM review_items WHERE batch=? ORDER BY rowid',(bid,)).fetchall():
                    item=json.loads(row[1])
                    if item['status']!='pending':continue
                    item.update(status='claimed',owner=actor,skipped=False,version=item['version']+1)
                    c.execute('UPDATE review_items SET payload=? WHERE id=?',(self.db.encode(item),row[0]))
                    claimed.append(item['id'])
                    if len(claimed)>=count:break
                return {'claimed':claimed,'count':len(claimed)}

    def action(self,bid,iid,operation,body,actor,roles,*,include_summary=False):
        # Only revising a sample can update dataset files. SQLite serializes the
        # remaining review operations while an online backup reads the database.
        with self.lib._writing() if operation=='revise' else nullcontext():
            with self.db.transaction() as c:
                b=self._batch(c,bid,actor,roles)
                result=c.execute('SELECT payload FROM review_items WHERE id=? AND batch=?',(iid,bid)).fetchone()
                if not result:raise LibraryError('评测项不存在',404)
                item=json.loads(result[0]);key=body.get('request_id')
                if b.get('assignment_mode')=='assigned':
                    if operation in {'claim','release'}:
                        raise LibraryError('该批次由管理人员分配，不能领取或释放',409)
                    if operation!='reopen' and ('review' not in roles or item['owner']!=actor):
                        raise LibraryError('此样本未分配给你',404)
                hide_drafts=self._review_scope(b,actor,roles)=='mine'
                if operation in {'submit','revise'} and item.get('decision') and key and item['decision'].get('request_id')==key and item['decision']['reviewer']==actor:
                    return self._action_result(c,b,item,actor,roles,hide_drafts,include_summary)
                if body.get('version')!=item['version']:raise LibraryError('评测项已更新，请刷新',409)
                manager=bool(set(roles)&{'manage','develop'})
                if operation=='reopen':
                    if not manager or not body.get('reason','').strip():raise LibraryError('重开需要开发权限和原因',403)
                    if item['decision']:item['history'].append(item['decision'])
                    item.update(status='pending',owner=None,decision=None,saved={},revision=item['original_revision'],row=item['original_row'])
                    b['status']='in_progress'
                    if b.get('assignment_mode')=='assigned':
                        b['version']+=1
                else:
                    if b['status'] in {'closed','completed'}:raise LibraryError('批次已关闭或完成',409)
                    if operation=='release' and manager:
                        if not body.get('reason','').strip():raise LibraryError('重新分配需要原因')
                        item['history'].append({'released_by':actor,'reason':body['reason'],'saved':item.get('saved',{}),'time':_now()})
                        item.update(status='pending',owner=None)
                    else:
                        if 'review' not in roles or actor not in b['reviewers']:raise LibraryError('未获此批次评测权限',403)
                        if operation=='claim':
                            if item['status']!='pending':raise LibraryError('评测项已被领取',409)
                            item.update(status='claimed',owner=actor,skipped=False)
                        else:
                            if item['status']!='claimed' or item['owner']!=actor:raise LibraryError('领取归属已失效',409)
                            if operation=='release':item.update(status='pending',owner=None)
                            elif operation=='save':item.update(saved=body.get('draft',{}),skipped=bool(body.get('skipped')))
                            elif operation in {'submit','revise'}:
                                if not key:raise LibraryError('需要提交请求标识')
                                decision=self._validate_decision(b,body)
                                if operation=='revise':
                                    if decision['conclusion']!='pass' or not body.get('reason','').strip():raise LibraryError('修改并通过需要通过结论和修改原因')
                                    row=body.get('row')
                                    TrainingLifecycle(self.lib)._validate(dict(b,rows=[row]))
                                    if b['kind']=='draft':
                                        current=self.lib._get('drafts',b['source']);ids=current['sample_ids']
                                        if item['sample_id'] not in ids or revision(current['rows'][ids.index(item['sample_id'])])!=item['revision']:raise LibraryError('当前草稿修订已变化，整笔修改已取消',409)
                                        self.remember(c,item['sample_id'],row,item['revision'],body['reason'],actor)
                                        TrainingLifecycle(self.lib).edit(b['source'],item['sample_id'],row,expected_updated_at=current['updated_at'])
                                    new=self.remember(c,item['sample_id'],row,item['revision'],body['reason'],actor)
                                    decision.update(parent_revision=item['revision'],reason=body['reason'])
                                    item.update(row=row,revision=new)
                                decision.update(revision=item['revision'],reviewer=actor,time=_now(),request_id=key)
                                item.update(status='submitted',decision=decision,saved={},skipped=False)
                            else:raise LibraryError('操作无效')
                item['version']+=1
                c.execute('UPDATE review_items SET payload=? WHERE id=?',(self.db.encode(item),iid))
                if operation in {'submit','revise'}:
                    unfinished=c.execute(
                        "SELECT 1 FROM review_items WHERE batch=? AND json_extract(payload,'$.status') IS NOT 'submitted' LIMIT 1",
                        (bid,),
                    ).fetchone()
                    if not unfinished:
                        b['status']='completed'
                        c.execute('UPDATE review_batches SET payload=? WHERE id=?',(self.db.encode(b),bid))
                elif operation=='reopen':
                    c.execute('UPDATE review_batches SET payload=? WHERE id=?',(self.db.encode(b),bid))
                response=self._action_result(c,b,item,actor,roles,hide_drafts,include_summary)
        if operation!='revise':
            checkpoint(self.lib.root.parent)
        return response

    def _action_result(self,c,batch,item,actor,roles,mine,include_summary):
        item=self._participant_item(item) if mine else item
        if not include_summary:
            return item
        batch=self._summarize_batch(
            c,batch,include=False,owner=actor if mine else None,
            include_progress=bool(set(roles)&{'manage','develop'}),
        )
        return {'item':item,'batch':batch}

    def close(self,bid,actor,roles,version):
        if not set(roles)&{'manage','develop'}:raise LibraryError('需要开发权限',403)
        with self.db.transaction() as c:
            b=self._batch(c,bid,actor,roles)
            if b['version']!=version:raise LibraryError('批次已更新',409)
            b.update(status='closed',version=b['version']+1,closed_by=actor,closed_at=_now())
            c.execute('UPDATE review_batches SET payload=? WHERE id=?',(self.db.encode(b),bid));return b

    def delete(self,bid,actor,roles,version,*,discard_decisions=False):
        if not set(roles)&{'manage','develop'}:raise LibraryError('需要开发权限',403)
        # Review rows have no accompanying file writes. SQLite serializes this
        # transaction with assignment, review submission and export creation.
        with self.db.transaction() as c:
            b=self._batch(c,bid,actor,roles)
            if b['version']!=version:raise LibraryError('批次已更新，请刷新',409)
            if not (b['status']=='closed' and discard_decisions is True):
                reviewed=c.execute(
                    """SELECT 1 FROM review_items WHERE batch=? AND (
                        json_type(payload,'$.decision')='object' OR EXISTS (
                            SELECT 1 FROM json_each(payload,'$.history')
                            WHERE CASE WHEN type='object' THEN json_extract(value,'$.conclusion') IS NOT NULL END
                        )
                    ) LIMIT 1""", (bid,)
                ).fetchone()
                if reviewed:
                    raise LibraryError('删除已有评测记录的批次需先关闭，再确认删除记录',409)
            if c.execute("SELECT 1 FROM data_exports WHERE json_extract(payload,'$.batch')=? LIMIT 1",(bid,)).fetchone():
                raise LibraryError('批次已有导出快照，不能删除',409)
            c.execute('DELETE FROM review_context WHERE batch=?',(bid,))
            c.execute('DELETE FROM review_items WHERE batch=?',(bid,))
            c.execute('DELETE FROM review_batches WHERE id=?',(bid,))
        checkpoint(self.lib.root.parent)
        return {'deleted':bid}

    def passed(self,bid,actor,roles):
        return [i for i in self.detail(bid,actor,roles)['items'] if i['decision'] and i['decision']['conclusion']=='pass']

    def derive(self,bid,actor,roles):
        from app.schemas.data_library import DraftCreate
        if not set(roles)&{'manage','develop'}:raise LibraryError('需要开发权限',403)
        with self.lib._writing():
            b=self.detail(bid,actor,roles);items=self.passed(bid,actor,roles)
            if not items:raise LibraryError('没有通过的样本')
            rec=self.lib.create_draft(DraftCreate(name=b['name']+' · 通过样本',modality=b['modality'],training_type=b['training_type']))
            rec=self.lib._get('drafts',rec['id'])
            rec.update(rows=[i['row'] for i in items],sample_ids=[i['sample_id'] for i in items],sample_sources={i['sample_id']:i['sources'] for i in items},media_bindings=b['media_bindings'],review_references={i['sample_id']:{'batch':bid,'revision':i['revision'],'item':i['id']} for i in items})
            self.db.put('drafts',rec);return rec

    def current_status(self,draft_id,actor,roles):
        if not set(roles)&{'manage','develop'}:raise LibraryError('需要开发权限',403)
        draft=self.lib._get('drafts',draft_id)
        current={sid:revision(row) for sid,row in zip(draft['sample_ids'],draft['rows'])}
        result=[]
        referenced={r.get('batch') for r in draft.get('review_references',{}).values()}
        for batch in self.list(actor,roles):
            if batch['draft_id']!=draft_id and batch['id'] not in referenced:continue
            items=self.detail(batch['id'],actor,roles)['items']
            applicable=[i for i in items if i['decision'] and current.get(i['sample_id'])==i['revision']]
            result.append({'id':batch['id'],'name':batch['name'],'sampled':batch['sampled'],'batch_count':batch['count'],'current_total':len(current),'applicable':len(applicable),'passed':sum(i['decision']['conclusion']=='pass' for i in applicable),'stale':sum(i['decision'] is not None and current.get(i['sample_id'])!=i['revision'] for i in items)})
        return {'draft_id':draft_id,'current_total':len(current),'batches':result}
