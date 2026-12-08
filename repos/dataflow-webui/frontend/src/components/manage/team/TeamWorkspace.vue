<template>
    <section class="workspace">
        <header>
            <div>
                <small>{{ project?.name || '系统管理' }}</small>
                <h1>{{ tab === 'reviews' && !canManageReviews ? '我的评测任务' : titles[tab] }}</h1>
                <p>{{ subtitles[tab] }}</p>
            </div>
            <button :disabled="busy || (tab === 'reviews' && reviewListLoading)" @click="refreshWorkspace">刷新</button>
        </header>
        <nav class="tabs">
            <button
                v-for="t in tabs"
                :key="t"
                :class="{ selected: tab === t }"
                @click="changeTab(t)"
            >
                {{ titles[t] }}
            </button>
        </nav>
        <p v-if="error && (tab !== 'reviews' || !batch)" role="alert" class="team-error feedback">{{ error }}</p>
        <p v-if="notice && (tab !== 'reviews' || !batch)" role="status" class="feedback">{{ notice }}</p>
        <template v-if="tab === 'sources'">
            <div class="tools">
                <label
                    >生成情况<select v-model="filter" @change="writeWorkspaceState('source-filter', filter); offset = 0; loadSources()">
                        <option value="">全部来源</option>
                        <option v-for="(name, k) in filters" :key="k" :value="k">{{ name }}</option>
                    </select></label
                ><span>{{ sources.total }} 个来源</span>
            </div>
            <div class="table-wrap">
                <table>
                    <thead>
                        <tr>
                            <th>原始数据集</th>
                            <th>生成情况</th>
                            <th>内容身份</th>
                            <th></th>
                        </tr>
                    </thead>
                    <tbody>
                        <template v-for="s in sources.items" :key="s.id"
                            ><tr>
                                <td>
                                    <strong>{{ s.name }}</strong>
                                </td>
                                <td>
                                    <span v-if="s.datasets.length" class="badge good"
                                        >已生成 {{ s.datasets.length }} 个数据集</span
                                    ><span v-if="s.active.length" class="badge"
                                        >生成中 {{ s.active.length }} 个任务</span
                                    ><span v-if="s.pending.length" class="badge warn"
                                        >待收集 {{ s.pending.length }} 个任务</span
                                    ><span v-if="s.releases.length" class="badge good"
                                        >已发布 {{ s.releases.length }} 个版本</span
                                    ><span
                                        v-if="!s.generated && !s.active.length && !s.pending.length"
                                        >未生成</span
                                    ><small v-if="s.zero_samples.length">已完成，无有效样本</small>
                                </td>
                                <td>
                                    <span v-if="s.old_content.length" class="badge warn"
                                        >结果基于旧内容</span
                                    ><small v-if="s.unknown_source.length">来源待确认</small>
                                </td>
                                <td>
                                    <button @click="expanded = expanded === s.id ? '' : s.id">
                                        关联详情
                                    </button>
                                </td>
                            </tr>
                            <tr v-if="expanded === s.id">
                                <td colspan="4" class="detail">
                                    <p>输入覆盖率：未知。产物条数不代表输入覆盖率。</p>
                                    <p v-for="d in s.datasets" :key="d.id">
                                        <a :href="draftUrl(d.id)" @click.prevent="openDraft(d.id)">{{ d.name }}</a> · 本来源
                                        {{ d.source_sample_count }} 条 / 集合
                                        {{ d.total_sample_count }} 条
                                        {{ d.archived ? '（已归档）' : '' }}
                                    </p>
                                    <p v-for="t in s.tasks" :key="t.task_id">
                                        任务 {{ t.task_id }} · {{ t.status }} ·
                                        {{ t.input_identity ? '输入已固定' : '来源待确认' }}
                                    </p>
                                    <p v-for="r in s.releases" :key="r.id">
                                        发布 {{ r.id }} · 本来源 {{ r.source_sample_count }} 条
                                    </p>
                                </td>
                            </tr></template
                        >
                    </tbody>
                </table>
            </div>
            <div class="pager">
                <button
                    :disabled="offset === 0"
                    @click="
                        offset = Math.max(0, offset - 30);
                        loadSources()
                    "
                >
                    上一页</button
                ><span
                    >{{ offset + 1 }}–{{ Math.min(offset + 30, sources.total) }} /
                    {{ sources.total }}</span
                ><button
                    :disabled="offset + 30 >= sources.total"
                    @click="
                        offset += 30;
                        loadSources()
                    "
                >
                    下一页
                </button>
            </div>
        </template>
        <template v-if="tab === 'reviews'">
            <details v-if="canManageReviews" ref="reviewCreatePanel" class="card" :open="!!selection?.source" @toggle="loadReviewChoicesOnOpen">
                <summary>发起人工评测</summary>
                <p v-if="reviewChoicesLoading" role="status">正在加载数据集与版本…</p>
                <p v-if="reviewChoicesError" role="alert" class="team-error">
                    {{ reviewChoicesError }}
                    <button type="button" @click="loadReviewChoices">重试</button>
                </p>
                <form class="grid" @submit.prevent="createReview">
                    <label
                        >数据集或版本<select v-model="reviewForm.source" required>
                            <option value="">请选择</option>
                            <option v-for="c in choices" :key="c.id" :value="c.id">
                                {{ c.label }}
                            </option>
                        </select></label
                    ><label
                        >抽样数量<input
                            v-model.number="reviewForm.count"
                            type="number"
                            min="1"
                            placeholder="留空为全量" /></label
                    ><label>随机种子<input v-model="reviewForm.seed" /></label
                    ><label>批次名称<input v-model="reviewForm.name" placeholder="可选" /></label
                    ><p class="wide">创建后可在批次内分配样本。</p>
                    <label>评测方式
                        <select v-model="reviewForm.scoring_mode">
                            <option value="quick">精简评测</option>
                            <option value="detailed">详细评分</option>
                        </select>
                    </label>
                    <details v-if="reviewForm.scoring_mode === 'detailed'" class="wide">
                        <summary>评分模板</summary>
                        <textarea v-model="templateJson" rows="7" />
                    </details>
                    <div class="wide">
                        <button class="primary" :disabled="busy || !reviewChoicesReady">创建固定批次</button>
                    </div>
                </form>
            </details>
            <div v-if="!batch" class="table-wrap">
                <table>
                    <thead>
                        <tr>
                            <th>批次</th>
                            <th>进度</th>
                            <th>范围</th>
                            <th>状态</th>
                            <th></th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr v-for="b in batches" :key="b.id">
                            <td>
                                <strong>{{ b.name }}</strong
                                ><small>{{ date(b.created_at) }}</small>
                            </td>
                            <td>
                                {{ b.summary.submitted }} / {{ b.summary.total }} 已提交 ·
                                {{ b.summary.pass }} 通过
                            </td>
                            <td>
                                {{ b.sampled ? '抽样' : '全量' }} {{ b.count }} /
                                {{ b.total_available }}
                            </td>
                            <td>{{ state(b.status) }}</td>
                            <td><button :disabled="busy" @click="openBatch(b.id)">进入评测</button><button v-if="canManageReviews && b.summary.submitted === 0" :disabled="busy" @click="deleteBatch(b)">删除批次</button></td>
                        </tr>
                    </tbody>
                </table>
                <p v-if="reviewListLoading" class="empty" role="status">正在加载评测批次…</p>
                <p v-else-if="reviewListError" class="empty team-error" role="alert">批次加载失败。{{ reviewListError }}</p>
                <p v-else-if="reviewListLoaded && !batches.length" class="empty">
                    暂无人工评测批次。{{
                        canManageReviews ? '可在上方发起评测。' : '分配给你的批次会显示在这里。'
                    }}
                </p>
            </div>
            <template v-else
                ><div class="tools">
                    <button @click="leaveBatch">← 批次列表</button><strong>{{ batch.name }}</strong
                    ><span>{{ batch.sampled ? '结论仅覆盖抽中样本' : '全量批次' }}</span
                    ><button v-if="canManageReviews && can('datasets.edit')" @click="derive">整理通过样本</button
                    ><button v-if="canManageReviews && batch.status !== 'closed'" @click="closeBatch">
                        关闭批次
                    </button>
                </div>
                <div class="metrics">
                    <div
                        v-for="(label, key) in {
                            total: '批次样本',
                            submitted: '已提交',
                            pass: '通过',
                            needs_changes: '需修改',
                            reject: '拒绝'
                        }"
                        :key="key"
                    >
                        <b>{{ batch.summary[key] }}</b
                        ><span>{{ label }}</span>
                    </div>
                    <div>
                        <b>{{
                            batch.summary.pass_rate === null
                                ? '暂无'
                                : Math.round(batch.summary.pass_rate * 100) + '%'
                        }}</b
                        ><span>通过 / 已提交</span>
                    </div>
                </div>
                <section v-if="canManageReviews && batch.assignment" class="card assignment-panel">
                    <h3>评测进度</h3>
                    <p>
                        {{ batch.assignment.progress.length }} 位评测员 ·
                        已提交 {{ batch.summary.submitted }} / {{ batch.summary.total }} 条
                        （{{ completionPercent(batch.summary.submitted, batch.summary.total) }}） ·
                        {{ assignedBatch ? '待分配' : '待领取' }} {{ batch.assignment.unassigned }} 条
                    </p>
                    <table v-if="batch.assignment.progress.length">
                        <thead>
                            <tr><th scope="col">评测员</th><th scope="col">{{ assignedBatch ? '已分配' : '已领取' }}</th><th scope="col">已提交</th><th scope="col">待提交</th><th scope="col">完成率</th></tr>
                        </thead>
                        <tbody>
                            <tr v-for="member in batch.assignment.progress" :key="member.reviewer">
                                <td>{{ reviewerName(member.reviewer) }} <small v-if="assignedBatch && needsReassignment(member.reviewer) && member.assigned > member.submitted">待改派</small></td>
                                <td>{{ member.assigned }}</td>
                                <td>{{ member.submitted }}</td>
                                <td>{{ member.assigned - member.submitted }}</td>
                                <td>{{ completionPercent(member.submitted, member.assigned) }}</td>
                            </tr>
                        </tbody>
                    </table>
                    <p v-if="assignmentPeopleError" role="alert" class="team-error">
                        {{ assignmentPeopleError }}
                        <button type="button" @click="loadAssignmentPeople()">重试</button>
                    </p>
                    <p v-if="assignmentPending" role="status">正在保存评测分配…</p>
                    <p v-if="assignmentMessage" role="status" class="feedback">{{ assignmentMessage }}</p>
                    <p v-if="assignmentFailure" role="alert" class="team-error feedback">{{ assignmentFailure }}</p>
                    <form v-if="assignedBatch && batch.status === 'in_progress' && batch.assignment.unassigned" class="grid" @submit.prevent="assignBatch">
                        <h4 class="wide">任务分配</h4>
                        <label>评测员
                            <select v-model="selectedReviewers" multiple required aria-label="分配评测员">
                                <option v-for="person in eligibleReviewers" :key="person.id" :value="person.id">{{ person.name }}</option>
                            </select>
                        </label>
                        <label>分配方式
                            <select v-model="assignmentMode">
                                <option value="average">平均分配剩余样本</option>
                                <option value="manual">按人设定数量</option>
                            </select>
                        </label>
                        <div v-if="assignmentMode === 'manual' && selectedReviewers.length" class="wide grid">
                            <label v-for="uid in selectedReviewers" :key="uid">{{ reviewerName(uid) }}的样本数
                                <input v-model.number="assignmentCounts[uid]" type="number" min="1" :max="batch.assignment.unassigned" required />
                            </label>
                        </div>
                        <div v-if="allocationPlan.length" class="wide">
                            <small>分配预览：{{ allocationPlan.map(entry => reviewerName(entry.reviewer) + ' ' + entry.count + ' 条').join('，') }}</small>
                        </div>
                        <div class="wide">
                            <button class="primary" :disabled="busy || !validAllocation">{{ assignmentPending ? '正在分配…' : '确认分配' }}</button>
                        </div>
                    </form>
                </section>
                <div v-if="!assignedBatch && canReview && batch.status === 'in_progress'" class="tools">
                    <label class="bulk-count">领取数量<input v-model.number="claimCount" type="number" min="1" max="10000" /></label>
                    <button :disabled="busy" @click="claimMany">批量领取待领取样本</button>
                    <small>按列表顺序领取，已领取的样本不会重复分配。</small>
                </div>
                <p v-if="!item && error" role="alert" class="team-error feedback">{{ error }}</p>
                <p v-if="!item && notice" role="status" class="feedback">{{ notice }}</p>
                <p class="feedback" v-if="batch.summary.submitted">问题标签统计：{{ Object.entries(batch.summary.tags || {}).filter(([, count]) => count).map(([tag, count]) => `${tag} ${count} 条`).join(' · ') || '暂无' }}</p>
                <div v-if="item" ref="reviewWorkbench" class="workbench">
                    <aside>
                        <button
                            v-for="(i, n) in batch.items"
                            :key="i.id"
                            :class="{ selected: n === index }"
                            @click="selectItem(n)"
                        >
                            样本 {{ n + 1 }}<small>{{ itemState(i) }}</small>
                        </button>
                    </aside>
                    <div class="review-body">
                        <div class="tools">
                            <strong>样本 {{ index + 1 }} / {{ batch.items.length }}</strong
                            ><span class="badge">{{ itemState(item) }}</span
                            ><button
                                v-if="
                                    !assignedBatch && canReview &&
                                    item.status === 'pending' &&
                                    batch.status === 'in_progress'
                                "
                                @click="actItem('claim')"
                            >
                                领取此条</button
                            ><button
                                v-if="owned && !assignedBatch"
                                @click="actItem('release', { reason: '本人释放' })"
                            >
                                释放</button
                            ><button
                                v-if="!assignedBatch && canManageReviews && !owned && item.status === 'claimed' && batch.status === 'in_progress'"
                                :disabled="busy"
                                @click="releaseClaim"
                            >
                                释放领取
                            </button
                            ><button
                                v-if="canManageReviews && item.status === 'submitted'"
                                @click="reopen"
                            >
                                重开
                            </button>
                        </div>
                        <details v-if="canManageReviews && assignedBatch && item.status === 'claimed' && batch.status === 'in_progress'"
                            :key="item.id" class="card reassign-panel">
                            <summary>改派此条样本</summary>
                            <p v-if="Object.keys(item.saved || {}).length">原评测员已保存草稿，改派后将归档草稿，新评测员从空白表单开始。</p>
                            <form class="grid" @submit.prevent="reassignItem">
                                <label>新评测员
                                    <select v-model="reassignTo" required>
                                        <option value="">请选择</option>
                                        <option v-for="person in eligibleReviewers.filter(person => person.id !== item.owner)" :key="person.id" :value="person.id">{{ person.name }}</option>
                                    </select>
                                </label>
                                <label>改派原因<input v-model.trim="reassignReason" required /></label>
                                <div class="wide"><button type="submit" :disabled="busy || !reassignTo || !reassignReason">确认改派</button></div>
                            </form>
                        </details>
                        <div :key="item.id" class="columns">
                            <section class="card">
                                <h3>{{ dpoContent ? "Prompt" : "Input" }}</h3>
                                <template v-if="dpoContent?.question">
                                    <h4 class="model-field-label">问题</h4>
                                    <ReviewMath class="dpo-question" :text="dpoContent.question" />
                                </template>
                                <template v-if="paperSource">
                                    <h4 class="model-field-label">论文标题</h4>
                                    <p class="paper-title">{{ paperSource.title }}</p>
                                    <h4 class="model-field-label evidence-label">论文证据</h4>
                                    <details v-for="(evidence, n) in paperSource.evidence" :key="item.id + ':' + n"
                                        class="paper-evidence" :open="n === 0">
                                        <summary>
                                            {{ evidence.id ? '证据 ' + evidence.id : '样本证据' }}
                                            <small v-if="evidence.page"> · PDF 第 {{ evidence.page }} 页</small>
                                            <small v-if="evidence.kind && evidence.kind !== 'unknown'"> · {{ evidence.kind }}</small>
                                        </summary>
                                        <ReviewMath :text="evidence.text" />
                                    </details>
                                </template>
                                <ReviewMath v-else-if="dpoContent" :text="dpoContent.prompt" />
                                <template v-else-if="item.row.input !== undefined">
                                    <ReviewMath v-if="typeof item.row.input === 'string'" :text="item.row.input" />
                                    <p v-else class="preserve">{{ JSON.stringify(item.row.input, null, 2) }}</p>
                                </template>
                                <p v-if="item.source_missing && !paperSource" class="warn feedback">
                                    来源缺失或待确认，可记录无法判断及原因。
                                </p>
                                <img
                                    v-for="mid in media"
                                    :key="mid"
                                    :src="`/api/v1/team-data/reviews/${batch.id}/items/${item.id}/media/${mid}`"
                                    alt="样本引用图片"
                                />
                                <template v-for="file in previewFiles" :key="file.id">
                                    <p><a :href="reviewFileUrl(file)" target="_blank" rel="noopener">查看 {{ file.name }}</a></p>
                                    <iframe :src="reviewFileUrl(file)" :title="file.name"
                                        :sandbox="/\.pdf$/i.test(file.name) ? undefined : 'allow-same-origin'"
                                        class="context-frame" loading="lazy"></iframe>
                                </template>
                            </section>
                            <section class="card">
                                <template v-if="item.row.messages && !dpoContent"
                                    ><article v-for="(m, n) in item.row.messages" :key="n">
                                        <strong>{{ m.role }}</strong>
                                        <ReviewMath v-if="typeof m.content === 'string'" :text="m.content" />
                                        <p v-else class="preserve">{{ m.content }}</p>
                                    </article></template
                                >
                                <div v-else v-for="[k, v] in generatedFields" :key="k" class="field">
                                    <strong v-if="k === 'instruction' || k === 'output' || (dpoContent && (k === 'chosen' || k === 'rejected'))"
                                        class="generated-field-label">{{ fieldLabel(k) }}</strong>
                                    <small v-else>{{ fieldLabel(k) }}</small>
                                    <ReviewMath v-if="typeof v === 'string'" :text="v" />
                                    <p v-else class="preserve">{{ JSON.stringify(v, null, 2) }}</p>
                                </div>
                            </section>
                        </div>
                        <form class="card review-bar" aria-label="人工评测" @submit.prevent="submit">
                            <p v-if="error" role="alert" class="team-error feedback">{{ error }}</p>
                            <p v-if="notice" role="status" class="feedback">{{ notice }}</p>
                            <div class="review-controls">
                                <fieldset v-if="owned" class="review-actions" :disabled="busy">
                                    <div class="conclusions" role="group" aria-label="最终结论">
                                        <button v-for="(label, value) in reviewConclusions" :key="value" type="button"
                                            :aria-pressed="conclusion === value" @click="conclusion = value">{{ label }}</button>
                                    </div>
                                    <button type="button" @click="save(true)">跳过</button>
                                    <button class="primary" :disabled="!canSubmitReview">提交并下一条</button>
                                </fieldset>
                                <div class="sample-navigation" role="group" aria-label="切换样本">
                                    <button type="button" :disabled="busy || index === 0" @click="selectItem(index - 1)">上一条</button>
                                    <button type="button" :disabled="busy || index + 1 >= batch.items.length" @click="selectItem(index + 1)">下一条</button>
                                </div>
                            </div>
                            <fieldset v-if="owned" class="review-fields" :disabled="busy">
                                <details v-if="!quickReview" :key="'scores-' + item.id" open>
                                    <summary>详细评分</summary>
                                    <div
                                        v-for="d in batch.template.dimensions"
                                        :key="d.id"
                                        class="score"
                                    >
                                        <label
                                            >{{ d.name }}<small>{{ d.description }}</small></label
                                        ><select v-model="scores[d.id]" :aria-label="d.name">
                                            <option value="">请选择</option>
                                            <option v-for="n in 5" :key="n" :value="n">
                                                {{ n }} 分
                                            </option>
                                            <option value="unknown">无法判断</option></select
                                        ><input
                                            v-if="scores[d.id] === 'unknown'"
                                            v-model="unknown[d.id]"
                                            placeholder="无法判断的原因"
                                        />
                                    </div>
                                </details>
                                <div v-if="showReviewTags" class="tag-options">
                                    <span>{{ quickReview && needsReviewReason ? '问题标签（至少选一项）' : '问题标签（可选）' }}</span>
                                    <div>
                                        <label v-for="t in batch.template.tags" :key="t" class="tag-option" :class="{ 'tag-selected': tags.includes(t) }">
                                            <input type="checkbox" v-model="tags" :value="t" />{{ t }}
                                        </label>
                                    </div>
                                </div>
                                <label v-if="requiresReviewComment" class="review-comment">说明
                                    <textarea v-model="comment" rows="2" />
                                </label>
                                <details :key="'options-' + item.id">
                                    <summary>更多操作</summary>
                                    <label v-if="!requiresReviewComment">评语（可选）<textarea v-model="comment" rows="2" /></label>
                                    <button type="button" @click="save(false)">保存草稿</button>
                                    <details v-if="can('datasets.edit')">
                                        <summary>修改并通过</summary>
                                        <label>修订内容<textarea v-model="revised" rows="8" /></label>
                                        <label>修改原因<input v-model="reason" /></label>
                                        <button type="button" @click="revise">保存修订并通过</button>
                                    </details>
                                </details>
                            </fieldset>
                            <p v-if="item.decision" class="feedback">
                                {{ result(item.decision.conclusion) }} ·
                                {{ item.decision.reviewer }} · {{ date(item.decision.time)
                                }}<br />问题标签：{{ item.decision.tags?.join('、') || '无' }}<br />{{ item.decision.comment }}
                            </p>
                            <details v-if="item.history.length">
                                <summary>历史记录</summary>
                                <pre>{{ item.history }}</pre>
                            </details>
                        </form>
                    </div>
                </div></template
            >
        </template>
        <template v-if="tab === 'exports'"
            ><section class="card">
                <h2>创建导出快照</h2>
                <form class="grid" @submit.prevent="createExport">
                    <label
                        v-if="!exportForm.format.startsWith('review_')">来源<select v-model="exportForm.source">
                            <option value="">请选择</option>
                            <option v-for="c in choices" :key="c.id" :value="c.id">
                                {{ c.label }}
                            </option>
                        </select></label
                    ><label
                        >样本范围<select v-model="exportForm.batch">
                            <option value="">全部样本</option>
                            <option v-for="b in batches" :key="b.id" :value="b.id">
                                仅此批次通过 · {{ b.name }}
                            </option>
                        </select></label
                    ><label
                        >格式<select v-model="exportForm.format">
                            <option v-for="(name, k) in exportFormats" :key="k" :value="k">
                                {{ name }}
                            </option>
                        </select></label
                    ><label v-if="exportForm.format === 'package'"
                        >包内格式<select v-model="exportForm.data_format">
                            <option
                                v-for="k in ['jsonl', 'alpaca', 'messages', 'dpo']"
                                :key="k"
                                :value="k"
                            >
                                {{ formats[k] }}
                            </option>
                        </select></label
                    >
                    <details class="wide">
                        <summary>字段映射</summary>
                        <p>键为目标字段，值为已有源字段；input 可留空。</p>
                        <textarea v-model="mapping" rows="3" />
                    </details>
                    <label v-if="exportForm.format !== 'package'" class="wide check"
                        ><input type="checkbox" v-model="referencesOnly" />确认仅 JSONL
                        不包含媒体，只保留相对引用。</label
                    >
                    <div class="wide tools">
                        <button type="button" @click="previewExport">检查兼容性</button
                        ><button class="primary" :disabled="!preview || busy">确认创建快照</button>
                    </div>
                </form>
                <div v-if="preview" class="feedback">
                    <p>
                        兼容 {{ preview.compatible }} / {{ preview.total }} 条 ·
                        {{ preview.media_included ? '包含媒体' : '不包含媒体' }}
                    </p>
                    <p>
                        输出：{{ preview.output_fields?.join('、') }} · 排除：{{
                            preview.excluded_fields?.join('、') || '无'
                        }}
                    </p>
                    <p v-for="e in preview.errors" :key="e.sample_id" class="team-error">
                        {{ e.sample_id }}：{{ e.error }}
                    </p>
                </div>
            </section>
            <div class="table-wrap">
                <table>
                    <thead>
                        <tr>
                            <th>创建时间</th>
                            <th>来源 / 格式</th>
                            <th>样本数</th>
                            <th>状态</th>
                            <th></th>
                        </tr>
                    </thead>
                    <tbody>
                        <template v-for="e in exports" :key="e.id"
                            ><tr>
                                <td>{{ date(e.created_at) }}</td>
                                <td>
                                    {{ e.kind === 'release' ? '发布版本' : '草稿快照' }} ·
                                    {{ e.format }}
                                </td>
                                <td>{{ e.row_count }}</td>
                                <td>
                                    {{ state(e.status)
                                    }}<small class="team-error">{{ e.error }}</small>
                                </td>
                                <td>
                                    <a
                                        v-if="e.status === 'ready'"
                                        :href="`/api/v1/team-data/exports/${e.id}/download`"
                                        download
                                        >下载</a
                                    ><button @click="expanded = expanded === e.id ? '' : e.id">
                                        清单
                                    </button><button v-if="e.status==='ready'" @click="expireExport(e.id)">清理临时文件</button>
                                </td>
                            </tr>
                            <tr v-if="expanded === e.id">
                                <td colspan="5">
                                    <pre>{{ JSON.stringify(e, null, 2) }}</pre>
                                </td>
                            </tr></template
                        >
                    </tbody>
                </table>
                <p v-if="!exports.length" class="empty">
                    暂无导出。创建快照不会发布版本或启动训练。
                </p>
            </div></template
        >
    </section>
</template>
<script setup>
import {readWorkspaceState,writeWorkspaceState} from '@/hooks/dataflow/workspaceState'
import { ref, computed, inject, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import { request } from './client'
import ReviewMath from './ReviewMath.vue'
import { dpoReviewContent, paperReviewSource, previewReviewFiles } from './reviewSource'
const props = defineProps(['user', 'project', 'selection'])
const teamWorkspace = inject('teamWorkspace', null)
const router = useRouter()
const can = permission => props.project?.permissions?.includes(permission) ?? false
const canManageReviews = computed(() => can('reviews.manage')),
    canReview = computed(() => can('reviews.participate'))
const titles = {
        sources: '来源与生成情况',
        reviews: '人工评测',
        exports: '数据导出'
    },
    subtitles = {
        sources: '从原始输入追溯生成任务、样本和发布成果。',
        reviews: '对照来源检查固定样本，保存评分、评语与修订。',
        exports: '选择草稿或发布版本，检查格式并下载固定内容。'
    },
    formats = {
        jsonl: '原始 JSONL',
        alpaca: 'Alpaca',
        messages: '对话 JSONL',
        dpo: 'DPO JSONL',
        package: '数据与媒体 ZIP（图文推荐）',
        review_csv: '评测明细 CSV',
        review_jsonl: '评测明细 JSONL'
    },
    filters = {
        generated: '有生成成果',
        active: '有活动任务',
        pending: '有待收集结果',
        published: '有发布版本',
        unknown_source: '来源待确认'
    }
const tabs = computed(() => [
    ...(can('lineage.view') ? ['sources'] : []),
    ...(canManageReviews.value || canReview.value ? ['reviews'] : []),
    ...(can('datasets.export') || can('reviews.export') ? ['exports'] : [])
])
const exportFormats = computed(() => Object.fromEntries(Object.entries(formats).filter(([key]) =>
    can(key.startsWith('review_') ? 'reviews.export' : 'datasets.export'))))
const tab = ref(tabs.value[0]),
    busy = ref(false),
    error = ref(''),
    notice = ref(''),
    expanded = ref(''),
    filter = ref(readWorkspaceState('source-filter', 'generated')),
    offset = ref(readWorkspaceState('source-offset', 0)),
    sources = ref({ items: [], total: 0 }),
    drafts = ref([]),
    releases = ref([]),
    batches = ref([]),
    exports = ref([]),
    batch = ref(null),
    index = ref(0),
    scores = ref({}),
    unknown = ref({}),
    conclusion = ref(''),
    comment = ref(''),
    tags = ref([]),
    revised = ref(''),
    reason = ref(''),
    baseline = ref(''),
    claimCount = ref(20)
const eligibleReviewers = ref([])
const selectedReviewers = ref([])
const assignmentPeopleReady = ref(false)
const assignmentPeopleError = ref('')
const assignmentPending = ref(false)
const assignmentMessage = ref('')
const assignmentFailure = ref('')
const assignmentMode = ref('average')
const assignmentCounts = ref({})
const reassignTo = ref('')
const reassignReason = ref('')
const assignedBatch = computed(() => batch.value?.assignment_mode === 'assigned')
const allocationPlan = computed(() => {
    const staff = selectedReviewers.value
    const total = batch.value?.assignment?.unassigned ?? 0
    if (!staff.length) return []
    return staff.map((reviewer, index) => ({
        reviewer,
        count: assignmentMode.value === 'average'
            ? Math.floor(total / staff.length) + Number(index < total % staff.length)
            : assignmentCounts.value[reviewer] ?? 0
    }))
})
const validAllocation = computed(() => {
    const plan = allocationPlan.value
    const count = plan.reduce((total, entry) => total + entry.count, 0)
    return assignmentPeopleReady.value && count > 0 && count <= (batch.value?.assignment?.unassigned ?? 0) &&
        plan.every(entry => Number.isInteger(entry.count) && (assignmentMode.value === 'average' || entry.count > 0))
})
const reviewListLoading = ref(false)
const reviewListLoaded = ref(false)
const reviewListError = ref('')
const reviewCreatePanel = ref(null)
const reviewWorkbench = ref(null)
const reviewConclusions = { pass: '通过', needs_changes: '需修改', reject: '拒绝' }
const quickReview = computed(() => batch.value?.scoring_mode === 'quick')
const needsReviewReason = computed(() => conclusion.value !== '' && conclusion.value !== 'pass')
const showReviewTags = computed(() => !quickReview.value || needsReviewReason.value || tags.value.length > 0)
const requiresReviewComment = computed(() => tags.value.includes('其他') || (!quickReview.value && needsReviewReason.value))
const canSubmitReview = computed(() => Boolean(conclusion.value) &&
    (!quickReview.value || !needsReviewReason.value || tags.value.length > 0) &&
    (!requiresReviewComment.value || Boolean(comment.value.trim())))
const reviewChoicesLoading = ref(false)
const reviewChoicesReady = ref(false)
const reviewChoicesError = ref('')
const templateJson = ref(
        JSON.stringify(
            {
                dimensions: [
                    { id: 'correctness', name: '正确性', required: true },
                    { id: 'support', name: '来源支持', required: true },
                    { id: 'usability', name: '表达与可用性', required: true }
                ],
                tags: ['事实错误', '缺少依据', '答非所问', '格式错误', '重复', '图片不匹配', '其他']
            },
            null,
            2
        )
    ),
    reviewForm = ref({ source: '', count: null, seed: '0', name: '', scoring_mode: 'quick' }),
    exportForm = ref({ source: '', batch: '', format: 'package', data_format: 'jsonl' }),
    mapping = ref('{}'),
    referencesOnly = ref(false),
    preview = ref(null)
const choices = computed(() => [
        ...drafts.value.map((d) => ({ id: d.id, label: d.name + ' · 当前草稿', kind: 'draft' })),
        ...releases.value.map((r) => ({
            id: r.id,
            label: r.name + ' · v' + r.version,
            kind: 'release'
        }))
    ]),
    item = computed(() => batch.value?.items[index.value]),
    owned = computed(
        () =>
            canReview.value && item.value?.owner === props.user.id &&
            item.value?.status === 'claimed' &&
            batch.value.status === 'in_progress'
    )
const dpoContent = computed(() => dpoReviewContent(batch.value?.training_type, item.value?.row))
const paperSource = computed(() => dpoContent.value ? dpoContent.value.paper : paperReviewSource(item.value?.row?.input))
const generatedFields = computed(() => dpoContent.value?.fields ??
    Object.entries(item.value?.row ?? {}).filter(([key]) => key !== 'input'))
const previewFiles = computed(() => previewReviewFiles(item.value?.context, paperSource.value))
function reviewFileUrl(file) {
    return `/api/v1/team-data/reviews/${batch.value.id}/items/${item.value.id}/context/${file.id}`
}
const media = computed(() => {
    const row = item.value?.row || {},
        refs = [...(row.images || []), ...(row.image ? [row.image] : [])]
    for (const m of row.messages || [])
        if (Array.isArray(m.content))
            for (const b of m.content)
                if (b.type === 'image_url')
                    refs.push(typeof b.image_url === 'object' ? b.image_url.url : b.image_url)
    return [...new Set(refs.map((r) => batch.value.media_bindings[r]).filter(Boolean))]
})
const formState = () =>
        JSON.stringify([
            scores.value,
            unknown.value,
            conclusion.value,
            comment.value,
            tags.value,
            revised.value,
            reason.value
        ]),
    dirty = computed(() => owned.value && baseline.value !== formState()),
    uuid = () => crypto.randomUUID(),
    date = (x) => new Date(x).toLocaleString(),
    state = (x) =>
        ({
            in_progress: '进行中',
            completed: '已完成',
            closed: '已关闭',
            ready: '可下载',
            preparing: '准备中',
            failed: '失败',
            expired: '已过期',
            cancelled: '已取消'
        })[x] || x,
    result = (x) => ({ pass: '通过', needs_changes: '需修改', reject: '拒绝' })[x] || x,
    fieldLabel = (k) =>
        (dpoContent.value && { chosen: 'Chosen', rejected: 'Rejected' }[k]) ||
        ({
            instruction: "Instruction",
            output: "Output",
            prompt: '问题',
            chosen: '优选回答',
            rejected: '较差回答'
        })[k] || k,
    itemState = (i) =>
        assignedBatch.value && i.status !== 'submitted' && i.owner && needsReassignment(i.owner)
            ? '待改派'
            : assignedBatch.value && i.status === 'claimed'
                ? i.owner === props.user.id ? '分配给我' : reviewerName(i.owner)
                : assignedBatch.value && i.status === 'pending'
                    ? '待分配'
                    : i.status === 'submitted'
            ? result(i.decision?.conclusion)
            : i.status === 'claimed'
              ? i.owner === props.user.id
                  ? '我已领取'
                  : '已被领取'
              : i.skipped
                ? '稍后处理'
                : '待领取',
    draftLocation = (id) => ({ path: '/m/training-datasets', query: { dataset: id } }),
    draftUrl = (id) => router.resolve(draftLocation(id)).href
async function openDraft(id) {
    if (teamWorkspace && !teamWorkspace.show(false)) return
    await router.push(draftLocation(id))
}
async function action(fn) {
    if (busy.value) return
    busy.value = true
    error.value = ''
    notice.value = ''
    try {
        await fn()
    } catch (e) {
        error.value = e.message
    } finally {
        busy.value = false
    }
}
function discard() {
    return !dirty.value || window.confirm('有未保存的评测内容，是否放弃并离开？')
}
async function changeTab(t) {
    if (!discard()) return
    tab.value = t
    batch.value = null
    await refresh()
}
async function loadSources() {
    writeWorkspaceState('source-offset', offset.value)
    sources.value = await request(
        `/api/v1/team-data/sources?offset=${offset.value}&limit=30${filter.value ? '&' + filter.value + '=true' : ''}${props.selection?.tab==='sources'&&props.selection.source?'&source='+encodeURIComponent(props.selection.source):''}`
    )
}
async function loadSourceChoices() {
    const nextDrafts = await request('/api/v1/library/drafts')
    const nextReleases = await Promise.all(
        nextDrafts.map(draft => request(`/api/v1/generation/drafts/${draft.id}/releases`))
    )
    drafts.value = nextDrafts
    releases.value = nextReleases.flat()
}
async function loadReviewChoices() {
    if (reviewChoicesLoading.value) return
    reviewChoicesLoading.value = true
    reviewChoicesReady.value = false
    reviewChoicesError.value = ''
    try {
        await loadSourceChoices()
        reviewChoicesReady.value = true
    } catch (cause) {
        reviewChoicesError.value = cause.message
    } finally {
        reviewChoicesLoading.value = false
    }
}
function loadReviewChoicesOnOpen(event) {
    if (event.currentTarget.open) loadReviewChoices()
}
async function loadReviewBatches() {
    if (reviewListLoading.value) return
    reviewListLoading.value = true
    reviewListError.value = ''
    try {
        batches.value = await request('/api/v1/team-data/reviews')
        reviewListLoaded.value = true
    } catch (cause) {
        reviewListError.value = cause.message
    } finally {
        reviewListLoading.value = false
    }
}
function refreshWorkspace() {
    if (tab.value === 'reviews' && batch.value) {
        if (!discard()) return
        return action(() => openRaw(batch.value.id, index.value))
    }
    if (tab.value === 'reviews' && reviewCreatePanel.value?.open) loadReviewChoices()
    return refresh()
}
async function refresh() {
    if (!tabs.value.includes(tab.value)) tab.value = tabs.value[0]
    if (tab.value === 'reviews') return loadReviewBatches()

    await action(async () => {
        if (tab.value === 'sources') await loadSources()
        if (tab.value === 'exports') {
            if (can('reviews.export') || canManageReviews.value || canReview.value) {
                batches.value = await request('/api/v1/team-data/reviews')
            }
            if (can('datasets.export')) await loadSourceChoices()
            if (!exportFormats.value[exportForm.value.format]) exportForm.value.format = Object.keys(exportFormats.value)[0]
            exports.value = await request('/api/v1/team-data/exports')
        }
    })
}
async function loadAssignmentPeople() {
    if (!canManageReviews.value) return
    assignmentPeopleReady.value = false
    assignmentPeopleError.value = ''
    try {
        eligibleReviewers.value = await request(`/team/projects/${props.project.id}/reviewers`)
        assignmentPeopleReady.value = true
        selectedReviewers.value = selectedReviewers.value.filter(uid => eligibleReviewers.value.some(person => person.id === uid))
    } catch (cause) {
        assignmentPeopleError.value = cause.message
    }
}
function completionPercent(submitted, total) {
    return total ? Math.round(submitted / total * 100) + '%' : '—'
}
function reviewerName(uid) {
    return eligibleReviewers.value.find(person => person.id === uid)?.name ??
        batch.value?.assignment?.progress.find(person => person.reviewer === uid)?.name ?? uid
}
function needsReassignment(uid) {
    return assignmentPeopleReady.value && !eligibleReviewers.value.some(person => person.id === uid)
}
async function submitAssignment(plan, successMessage) {
    if (!discard()) return
    await action(async () => {
        const id = batch.value.id
        const position = index.value
        assignmentPending.value = true
        assignmentMessage.value = ''
        assignmentFailure.value = ''
        try {
            await request(`/api/v1/team-data/reviews/${id}/assign`, plan)
            assignmentMessage.value = successMessage
            await openRaw(id, position)
        } catch (cause) {
            assignmentFailure.value = assignmentMessage.value
                ? '分配已保存，列表刷新失败。请刷新批次查看最新状态。'
                : cause.message
        } finally {
            assignmentPending.value = false
        }
    })
}
async function assignBatch() {
    if (!validAllocation.value) return
    await submitAssignment({
        version: batch.value.version,
        allocations: allocationPlan.value.filter(entry => entry.count > 0)
    }, '评测样本已分配。')
}
async function reassignItem() {
    await submitAssignment({
        item_id: item.value.id,
        version: item.value.version,
        reviewer: reassignTo.value,
        reason: reassignReason.value
    }, '样本已改派。')
}
async function createReview() {
    await action(async () => {
        const r = await request('/api/v1/team-data/reviews', {
            ...reviewForm.value,
            kind: choices.value.find((d) => d.id === reviewForm.value.source)?.kind || 'draft',
            count: reviewForm.value.count || undefined,
            template: reviewForm.value.scoring_mode === 'detailed' ? JSON.parse(templateJson.value) : undefined,
            assignment_mode: 'assigned',
            request_id: uuid()
        })
        await openRaw(r.id)
    })
}
async function openRaw(id, position = 0) {
    const previous = batch.value?.id
    batch.value = await request(`/api/v1/team-data/reviews/${id}`)
    index.value = Math.min(position, Math.max(0, batch.value.items.length - 1))
    if (previous !== id) {
        assignmentMessage.value = ''
        assignmentFailure.value = ''
        selectedReviewers.value = []
        assignmentCounts.value = {}
    }
    loadItem()
    if (canManageReviews.value && batch.value.assignment) loadAssignmentPeople()
}
async function openBatch(id) {
    await action(() => openRaw(id))
    if (!canManageReviews.value && batch.value?.id === id) {
        await nextTick()
        reviewWorkbench.value?.scrollIntoView({ block: 'start' })
    }
}
function loadItem() {
    reassignTo.value = ''
    reassignReason.value = ''
    const d = item.value?.decision || item.value?.saved || {}
    scores.value = {}
    unknown.value = {}
    for (const [k, v] of Object.entries(d.scores || {})) {
        scores.value[k] = typeof v === 'object' ? 'unknown' : v
        if (typeof v === 'object') unknown.value[k] = v.unknown
    }
    conclusion.value = d.conclusion || ''
    comment.value = d.comment || ''
    tags.value = d.tags || []
    revised.value = JSON.stringify(item.value?.row || {}, null, 2)
    reason.value = ''
    baseline.value = formState()
}
function selectItem(n) {
    if (!discard()) return
    index.value = n
    loadItem()
}
function leaveBatch() {
    if (!discard()) return
    batch.value = null
    assignmentMessage.value = ''
    assignmentFailure.value = ''
    refresh()
}
function decision() {
    return {
        scores: Object.fromEntries(
            Object.entries(scores.value)
                .filter(([, v]) => v !== '')
                .map(([k, v]) => [
                    k,
                    v === 'unknown' ? { unknown: unknown.value[k] || '' } : Number(v)
                ])
        ),
        conclusion: conclusion.value,
        comment: comment.value,
        tags: tags.value
    }
}
async function itemRaw(operation, extra = {}) {
    const n = index.value,
        id = batch.value.id
    await request(`/api/v1/team-data/reviews/${id}/items/${item.value.id}/${operation}`, {
        version: item.value.version,
        request_id: uuid(),
        ...extra
    })
    batch.value = await request(`/api/v1/team-data/reviews/${id}`)
    index.value = n
    loadItem()
}
async function actItem(operation, extra = {}) {
    await action(() => itemRaw(operation, extra))
}
async function claimMany() {
    if (!Number.isInteger(claimCount.value) || claimCount.value < 1 || claimCount.value > 10000) {
        error.value = '领取数量需为 1–10000 的整数'
        return
    }
    if (!discard()) return
    await action(async () => {
        const result = await request(`/api/v1/team-data/reviews/${batch.value.id}/claim`, { count: claimCount.value })
        batch.value = await request(`/api/v1/team-data/reviews/${batch.value.id}`)
        if (result.claimed.length) index.value = batch.value.items.findIndex(i => i.id === result.claimed[0])
        loadItem()
        notice.value = result.count ? `已领取 ${result.count} 条样本。` : '没有待领取的样本。'
    })
}
function advanceToPending() {
    const items = batch.value.items
    const current = index.value
    const eligible = (sample, n) => n !== current && sample.owner === props.user.id &&
        sample.status === 'claimed' && !sample.skipped
    let next = items.findIndex((sample, n) => n > current && eligible(sample, n))
    if (next < 0) next = items.findIndex(eligible)
    if (next < 0) return false
    index.value = next
    loadItem()
    return true
}
async function save(skipped) {
    await action(async () => {
        await itemRaw('save', { draft: decision(), skipped })
        if (skipped) advanceToPending()
        notice.value = skipped ? '已标记稍后处理。' : '草稿已保存。'
    })
}
async function submit() {
    if (!owned.value || !canSubmitReview.value) return
    await action(async () => {
        await itemRaw('submit', decision())
        notice.value = advanceToPending() ? '评测已提交。' : '评测已提交，当前没有其他待评测样本。'
    })
}
async function revise() {
    await action(() =>
        itemRaw('revise', {
            ...decision(),
            conclusion: 'pass',
            row: JSON.parse(revised.value),
            reason: reason.value
        })
    )
}
async function reopen() {
    const why = window.prompt('重开原因')
    if (why) await actItem('reopen', { reason: why })
}
async function releaseClaim() {
    const why = window.prompt('释放领取的原因')
    if (why?.trim()) await actItem('release', { reason: why.trim() })
}
async function closeBatch() {
    if (!window.confirm('关闭后保留已有结果，停止未完成项。继续？')) return
    await action(async () => {
        await request(`/api/v1/team-data/reviews/${batch.value.id}/close`, {
            version: batch.value.version
        })
        await openRaw(batch.value.id)
    })
}
async function deleteBatch(b) {
    if (!window.confirm(`删除「${b.name}」及其未提交的评测进度？此操作无法撤销。`)) return
    await action(async () => {
        await request(`/api/v1/team-data/reviews/${b.id}`, { version: b.version }, 'DELETE')
        batches.value = await request('/api/v1/team-data/reviews')
        notice.value = '批次已删除。'
    })
}
async function derive() {
    await action(async () => {
        const d = await request(`/api/v1/team-data/reviews/${batch.value.id}/derive`, {})
        notice.value = `已创建「${d.name}」，可在生成数据集发布。`
    })
}
function exportBody() {
    return {
        ...exportForm.value,
        kind: choices.value.find((d) => d.id === exportForm.value.source)?.kind || 'draft',
        batch: exportForm.value.batch || undefined,
        mapping: JSON.parse(mapping.value),
        media_policy: referencesOnly.value ? 'references_only' : undefined
    }
}
async function previewExport() {
    await action(async () => {
        preview.value = await request('/api/v1/team-data/exports/preview', exportBody())
    })
}
async function createExport() {
    await action(async () => {
        if (preview.value?.errors?.length) throw new Error('请修复不兼容样本')
        const r = await request('/api/v1/team-data/exports', {
            ...exportBody(),
            request_id: uuid()
        })
        exports.value = await request('/api/v1/team-data/exports')
        if (r.status === 'failed') throw new Error(r.error)
        notice.value = '快照已固定，可在下方下载。'
    })
}
async function expireExport(id){if(!window.confirm('只清理此导出的临时文件，发布版本和原始材料保留。继续？'))return;await action(async()=>{await request(`/api/v1/team-data/exports/${id}/expire`,{});exports.value=await request('/api/v1/team-data/exports')})}
watch(
    dirty,
    (changed) => { if (changed) notice.value = '' }
)
watch(
    [exportForm, mapping, referencesOnly],
    () => {
        preview.value = null
    },
    { deep: true }
)
watch(
    () => props.selection,
    (value) => {
        if (value && tabs.value.includes(value.tab || 'reviews')) {
            tab.value = value.tab || 'reviews'
            if(value.tab==='sources'){expanded.value=value.source||'';if(value.source){filter.value='';offset.value=0}}
            reviewForm.value.source = value.source || ''
            exportForm.value.source = value.source || ''
            refresh()
        }
    },
    { immediate: true }
)
const beforeLeave = (e) => {
    if (dirty.value) {
        e.preventDefault()
        e.returnValue = ''
    }
}
const workspaceLeave=e=>{if(!discard())e.preventDefault()}
onMounted(() => {
    window.addEventListener('dataflow-before-workspace-change',workspaceLeave)
    window.addEventListener('beforeunload', beforeLeave)
    refresh()
})
onBeforeUnmount(() => {window.removeEventListener('beforeunload', beforeLeave);window.removeEventListener('dataflow-before-workspace-change',workspaceLeave)})
</script>
<style scoped>
.workspace {
    max-width: 1440px;
    margin: auto;
    padding: 30px 40px 70px;
    font-size: 14px;
    line-height: 1.6;
}
header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24px;
}
h1 {
    font-size: 26px;
    font-weight: 600;
    margin: 5px 0;
}
header p,
small {
    color: var(--team-muted);
}
h2 {
    font-size: 17px;
    margin-bottom: 16px;
}
h3 {
    font-size: 14px;
    margin-bottom: 16px;
}
.tabs {
    display: flex;
    gap: 12px;
    border-bottom: 1px solid var(--team-border);
    padding-bottom: 12px;
    margin-bottom: 24px;
}
.tabs button {
    border-color: transparent;
}
.tools {
    display: flex;
    gap: 12px;
    align-items: center;
    flex-wrap: wrap;
    margin: 16px 0;
}
.tools > span:last-child {
    margin-left: auto;
}
.card,
.table-wrap {
    background: var(--team-panel);
    border: 1px solid var(--team-border);
    border-radius: 9px;
    overflow: hidden;
}
.card {
    padding: 22px;
    margin-bottom: 22px;
}
summary {
    cursor: pointer;
    font-weight: 500;
}
table {
    width: 100%;
    border-collapse: collapse;
    text-align: left;
}
th,
td {
    padding: 14px 18px;
    border-bottom: 1px solid var(--team-border);
    vertical-align: middle;
}
th {
    font-size: 12px;
    font-weight: 500;
    color: var(--team-muted);
    background: color-mix(in srgb, var(--team-border) 22%, transparent);
}
tr:last-child td {
    border-bottom: 0;
}
td small {
    display: block;
    font-size: 11px;
}
td button {
    margin-left: 8px;
}
a {
    color: var(--team-accent);
    text-decoration: none;
}
a:hover {
    text-decoration: underline;
}
.badge {
    display: inline-block;
    padding: 2px 8px;
    font-size: 12px;
    border-radius: 4px;
    background: #eef0fc;
    color: #5263bd;
    margin: 2px 5px 2px 0;
}
.good {
    color: #267159;
    background: #eaf6f0;
}
.warn {
    color: #966526;
    background: #fff4df;
}
.detail {
    background: color-mix(in srgb, var(--team-border) 12%, transparent);
}
.detail p {
    margin: 8px 0;
}
.grid,
.columns {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 18px 24px;
}
.wide {
    grid-column: 1/-1;
}
form {
    margin-top: 16px;
}
label {
    display: grid;
    gap: 7px;
    font-size: 13px;
    margin-bottom: 14px;
}
input,
textarea {
    font: inherit;
    color: inherit;
    background: var(--team-panel);
    border: 1px solid var(--team-border);
    border-radius: 6px;
    padding: 9px 12px;
    width: 100%;
}
select {
    width: 100%;
}
textarea {
    resize: vertical;
}
.check {
    display: flex;
    gap: 8px;
    align-items: center;
}
.check input {
    width: auto;
}
.tag-options > div { display: flex; flex-wrap: wrap; gap: 8px 16px; margin-top: 8px; }
.bulk-count { display: flex; align-items: center; gap: 8px; margin: 0; }
.bulk-count input { width: 88px; }
.tag-option { display: flex; align-items: center; gap: 6px; margin: 0; padding: 4px 8px; border: 1px solid var(--team-border); border-radius: 6px; cursor: pointer; }
.tag-option.tag-selected { color: var(--team-accent); border-color: var(--team-accent); background: color-mix(in srgb, var(--team-accent) 10%, var(--team-panel)); }
.tag-option input { appearance: auto; width: 16px; height: 16px; padding: 0; margin: 0; accent-color: var(--team-accent); }
.feedback {
    padding: 12px 16px;
    margin: 14px 0;
    background: color-mix(in srgb, var(--team-accent) 6%, var(--team-panel));
    border-radius: 6px;
    overflow-wrap: anywhere;
}
.empty {
    padding: 48px;
    text-align: center;
    color: var(--team-muted);
}
.metrics {
    display: flex;
    gap: 40px;
    flex-wrap: wrap;
    background: var(--team-panel);
    border: 1px solid var(--team-border);
    border-radius: 9px;
    padding: 20px 25px;
    margin: 20px 0;
}
.metrics div {
    display: grid;
}
.metrics b {
    font-size: 24px;
    font-weight: 600;
}
.metrics span {
    font-size: 12px;
    color: var(--team-muted);
}
.workbench {
    display: grid;
    grid-template-columns: 170px minmax(0, 1fr);
    gap: 22px;
}
.workbench aside {
    display: flex;
    flex-direction: column;
    gap: 5px;
    max-height: 650px;
    overflow: auto;
}
.workbench aside button {
    display: flex;
    justify-content: space-between;
    border-color: transparent;
}
.workbench aside small {
    font-size: 11px;
}
.review-body {
    min-width: 0;
}
.columns > .card {
    min-width: 0;
    max-height: min(650px, 56dvh);
    overflow: auto;
}
.review-bar {
    position: sticky;
    bottom: 8px;
    z-index: 2;
    max-height: 48dvh;
    overflow: auto;
    padding: 12px 16px;
    margin: 0;
    box-shadow: 0 4px 16px #14234314;
}
.review-bar .feedback {
    margin: 0 0 8px;
    padding: 5px 8px;
}
.review-controls,
.review-actions,
.conclusions,
.sample-navigation {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
}
.review-controls {
    justify-content: space-between;
}
.review-actions,
.review-fields {
    margin: 0;
    padding: 0;
}
.conclusions button[aria-pressed="true"] {
    background: color-mix(in srgb, var(--team-accent) 12%, var(--team-panel));
    color: var(--team-accent);
    border-color: var(--team-accent);
}
.review-fields > details,
.review-fields > .tag-options {
    margin-top: 8px;
}
.review-fields > details:first-child .score {
    margin: 6px 0;
}
.review-fields .review-comment {
    margin: 8px 0 0;
}
.model-field-label {
    margin: 0;
    color: var(--team-muted);
    font-size: 13px;
    font-weight: 500;
}
.dpo-question {
    margin-bottom: 18px;
}
.model-field-label.evidence-label {
    margin-top: 18px;
}
.paper-title {
    margin: 6px 0 0;
    font-size: 16px;
    line-height: 1.45;
    overflow-wrap: anywhere;
}
.paper-evidence {
    border-top: 1px solid var(--team-border);
    margin-top: 14px;
    padding-top: 12px;
}
.columns img {
    max-width: 100%;
    max-height: 420px;
    object-fit: contain;
    border-radius: 5px;
}
.field {
    margin-bottom: 20px;
}
.generated-field-label {
    font-size: 13px;
    font-weight: 700;
}
.preserve {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    margin-top: 7px;
}
fieldset {
    border: 0;
    min-width: 0;
}
.score {
    display: flex;
    gap: 16px;
    align-items: center;
    margin-bottom: 14px;
}
.score label {
    width: 170px;
    margin: 0;
}
.score select {
    max-width: 140px;
}
.score input {
    flex: 1;
}
details label {
    margin-top: 14px;
}
pre {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 350px;
    overflow: auto;
    padding: 14px;
    font-size: 12px;
}
code {
    display: block;
    overflow-wrap: anywhere;
}
button:disabled,
fieldset:disabled {
    opacity: 0.55;
}
button:disabled {
    cursor: default;
}
@media (max-width: 900px) {
    .workspace {
        padding: 24px 18px;
    }
    .grid,
    .columns,
    .workbench {
        grid-template-columns: 1fr;
    }
    .wide {
        grid-column: auto;
    }
    .workbench aside {
        flex-direction: row;
        max-height: 70px;
    }
    .workbench aside button {
        min-width: 130px;
    }
    .metrics {
        gap: 20px;
    }
    .table-wrap {
        overflow-x: auto;
    }
    .score {
        flex-wrap: wrap;
    }
}
</style>

<style scoped>.context-frame{width:100%;height:280px;border:1px solid var(--team-border);border-radius:6px;background:white;margin:10px 0}select[multiple]{min-height:90px}</style>

<style scoped>.table-wrap table{min-width:760px}.table-wrap th,.table-wrap td button{white-space:nowrap}</style>
