<template>
    <section v-if="pageAllowed" ref="workspace" class="workspace">
        <header>
            <div>
                <small>{{ project?.name || '系统管理' }}</small>
                <h1>{{ pageTitle }}</h1>
            </div>
            <div class="header-actions">
                <router-link v-if="batchId" :to="{ name: 'reviews' }" class="back-to-batches">← 批次列表</router-link>
                <button :disabled="busy || reviewListLoading" @click="refreshWorkspace">刷新</button>
            </div>
        </header>
        <p v-if="error && !batch" role="alert" class="team-error feedback">{{ error }}</p>
        <p v-if="notice && !batch" role="status" class="feedback">{{ notice }}</p>
        <template v-if="tab === 'reviews'">
            <details v-if="!batchId && canManageReviews" ref="reviewCreatePanel" class="card" :open="!!selectedSource" @toggle="loadReviewChoicesOnOpen">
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
                    <div class="wide">
                        <button class="primary" :disabled="busy || !reviewChoicesReady">创建固定批次</button>
                    </div>
                </form>
            </details>
            <div v-if="!batchId" class="table-wrap">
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
                            <td><button :disabled="busy" @click="router.push({ name: 'review-batch', params: { batchId: b.id } })">进入评测</button><button v-if="canManageReviews && (b.status === 'closed' || b.summary.submitted === 0)" :disabled="busy" @click="deleteBatch(b)">{{ deletingBatchId === b.id ? '正在删除…' : '删除批次' }}</button></td>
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
            <template v-else-if="batch">
                <div class="tools">
                    <span>{{ batch.sampled ? '结论仅覆盖抽中样本' : '全量批次' }}</span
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
                    <details :key="batch.id" class="review-progress">
                        <summary>
                            <strong>评测进度</strong>
                            <span class="progress-summary">
                                {{ batch.assignment.progress.length }} 位评测员 ·
                                已提交 {{ batch.summary.submitted }} / {{ batch.summary.total }} 条
                                （{{ completionPercent(batch.summary.submitted, batch.summary.total) }}） ·
                                {{ assignedBatch ? '待分配' : '待领取' }} {{ batch.assignment.unassigned }} 条
                            </span>
                        </summary>
                        <div v-if="batch.assignment.progress.length" class="review-progress-table">
                            <table>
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
                        </div>
                        <p v-else class="progress-summary">暂无评测员进度。</p>
                    </details>
                    <p v-if="assignmentPeopleError" role="alert" class="team-error">
                        {{ assignmentPeopleError }}
                        <button type="button" @click="loadAssignmentPeople()">重试</button>
                    </p>
                    <p v-if="assignmentPending" role="status">正在保存评测分配…</p>
                    <p v-if="assignmentMessage" role="status" class="feedback">{{ assignmentMessage }}</p>
                    <p v-if="assignmentFailure" role="alert" class="team-error feedback">{{ assignmentFailure }}</p>
                    <form v-if="assignedBatch && batch.status === 'in_progress' && batch.assignment.unassigned"
                        class="assignment-form" @submit.prevent="assignBatch">
                        <div class="assignment-heading">
                            <h4>任务分配</h4>
                            <fieldset class="assignment-modes" :disabled="busy">
                                <legend class="assignment-sr-only">分配方式</legend>
                                <label v-for="(label, mode) in assignmentModes" :key="mode"
                                    :class="{ 'is-selected': assignmentMode === mode }">
                                    <input v-model="assignmentMode" type="radio" name="assignment-mode" :value="mode" />
                                    {{ label }}
                                </label>
                            </fieldset>
                        </div>
                        <fieldset class="assignment-reviewers" :disabled="busy || !assignmentPeopleReady">
                            <legend class="assignment-sr-only">评测员</legend>
                            <div class="assignment-heading">
                                <div class="assignment-selection">
                                    <strong>评测员</strong>
                                    <small aria-live="polite">已选 {{ selectedReviewers.length }} 位</small>
                                </div>
                                <div v-if="eligibleReviewers.length" class="assignment-selection">
                                    <button type="button"
                                        :disabled="selectedReviewers.length === eligibleReviewers.length"
                                        @click="selectedReviewers = eligibleReviewers.map(person => person.id)">全选</button>
                                    <button type="button" :disabled="!selectedReviewers.length" @click="selectedReviewers = []">清空</button>
                                </div>
                            </div>
                            <p v-if="!assignmentPeopleReady && !assignmentPeopleError" role="status">正在加载评测员…</p>
                            <p v-else-if="assignmentPeopleReady && !eligibleReviewers.length">当前项目暂无可分配的评测员。</p>
                            <div v-else-if="assignmentPeopleReady" class="reviewer-grid">
                                <div v-for="person in eligibleReviewers" :key="person.id" class="reviewer-option"
                                    :class="{ 'is-selected': allocationCountsByReviewer.has(person.id) }">
                                    <label>
                                        <input v-model="selectedReviewers" type="checkbox" :value="person.id" />
                                        <span>{{ person.name }}</span>
                                    </label>
                                    <template v-if="allocationCountsByReviewer.has(person.id)">
                                        <small v-if="assignmentMode === 'average'" class="reviewer-count">
                                            {{ allocationCountsByReviewer.get(person.id) }} 条
                                        </small>
                                        <input v-else v-model.number="assignmentCounts[person.id]" class="reviewer-quantity"
                                            type="number" min="1" :max="batch.assignment.unassigned" required
                                            :aria-label="person.name + '的样本数'" placeholder="条数" />
                                    </template>
                                </div>
                            </div>
                        </fieldset>
                        <div class="assignment-footer">
                            <small v-if="allocatedSampleCount > batch.assignment.unassigned" class="team-error" role="alert">
                                超出待分配数量 {{ allocatedSampleCount - batch.assignment.unassigned }} 条
                            </small>
                            <small v-else aria-live="polite">
                                本次分配 {{ allocatedSampleCount }} / {{ batch.assignment.unassigned }} 条
                            </small>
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
                <div v-if="assignedBatch && canManageReviews" class="tools">
                    <strong>{{ showAllReviewItems ? '批次样本管理' : '我的评测样本' }}</strong>
                    <button type="button" :disabled="busy" @click="toggleReviewItems">
                        {{ showAllReviewItems ? '返回我的样本' : '管理全部样本' }}
                    </button>
                </div>
                <p v-if="assignedBatch && !showAllReviewItems && !reviewItems.length" class="empty">当前没有分配给你的样本。</p>
                <div v-if="item" class="workbench">
                    <aside>
                        <button
                            v-for="(i, n) in reviewItems"
                            :key="i.id"
                            :class="{ selected: n === index }"
                            @click="selectItem(n)"
                        >
                            样本 {{ n + 1 }}<small v-if="itemState(i)">{{ itemState(i) }}</small>
                        </button>
                    </aside>
                    <div class="review-body">
                        <div class="tools">
                            <strong>样本 {{ index + 1 }} / {{ reviewItems.length }}</strong
                            ><span v-if="itemState(item)" class="badge">{{ itemState(item) }}</span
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
                        <details v-if="canManageReviews && assignedBatch && showAllReviewItems && item.status === 'claimed' && batch.status === 'in_progress'"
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
                            <p v-if="skipPending" role="status" class="feedback">正在保存跳过状态…</p>
                            <p v-else-if="submitPending" role="status" class="feedback">正在提交评测…</p>
                            <p v-else-if="notice" role="status" class="feedback">{{ notice }}</p>
                            <div class="review-controls">
                                <fieldset v-if="owned" class="review-actions" :disabled="busy">
                                    <div class="conclusions" role="group" aria-label="最终结论">
                                        <button v-for="(label, value) in reviewConclusions" :key="value" type="button"
                                            :aria-pressed="conclusion === value" @click="conclusion = value">{{ label }}</button>
                                    </div>
                                    <button type="button" @click="skipReview">{{ skipPending ? '正在跳过…' : '跳过' }}</button>
                                    <button class="primary" :disabled="!canSubmitReview">{{ submitPending ? '正在提交…' : '提交并下一条' }}</button>
                                </fieldset>
                                <div class="sample-navigation" role="group" aria-label="切换样本">
                                    <button type="button" :disabled="busy || index === 0" @click="selectItem(index - 1)">上一条</button>
                                    <button type="button" :disabled="busy || index + 1 >= reviewItems.length" @click="selectItem(index + 1)">下一条</button>
                                </div>
                            </div>
                            <fieldset v-if="owned" class="review-fields" :disabled="busy">
                                <div v-if="showReviewTags" class="tag-options">
                                    <span>{{ needsReviewReason ? '问题标签（至少选一项）' : '问题标签（可选）' }}</span>
                                    <div>
                                        <label v-for="t in batch.template.tags" :key="t" class="tag-option" :class="{ 'tag-selected': tags.includes(t) }">
                                            <input type="checkbox" v-model="tags" :value="t" />{{ t }}
                                        </label>
                                    </div>
                                </div>
                                <label v-if="requiresReviewComment" class="review-comment">说明
                                    <textarea v-model="comment" rows="2" />
                                </label>
                            </fieldset>
                            <p v-if="item.decision" class="feedback">
                                {{ result(item.decision.conclusion) }} ·
                                {{ item.decision.reviewer }} · {{ date(item.decision.time)
                                }}<br />问题标签：{{ item.decision.tags?.join('、') || '无' }}<br />{{ item.decision.comment }}
                            </p>
                        </form>
                    </div>
                </div>
            </template>
            <p v-else-if="busy" class="empty" role="status">正在加载评测批次…</p>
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
    <p v-else class="workspace" role="alert">当前项目未授权访问此页面。</p>
</template>
<script setup>
import { ref, computed, inject, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { canOpenWorkspacePage, visibleWorkspacePages, workspacePages } from './permissions'
import { request } from './client'
import ReviewMath from './ReviewMath.vue'
import { dpoReviewContent, paperReviewSource, previewReviewFiles } from './reviewSource'
const { user, project } = inject('teamWorkspace')
const route = useRoute()
const router = useRouter()
const can = permission => project.value?.permissions?.includes(permission) ?? false
const canManageReviews = computed(() => can('reviews.manage'))
const canReview = computed(() => can('reviews.participate'))
const tab = computed(() => route.meta.workspacePage ?? visibleWorkspacePages(project.value)[0])
const pageAllowed = computed(() => canOpenWorkspacePage(tab.value, project.value))
const batchId = computed(() => route.name === 'review-batch' ? route.params.batchId : '')
const selectedSource = typeof route.query.source === 'string' ? route.query.source : ''
const workspace = ref(null)
const pageTitle = computed(() => batchId.value ? batch.value?.name || '评测工作台' :
    tab.value === 'reviews' && !canManageReviews.value ? '我的评测任务' : workspacePages[tab.value]?.title)
const formats = {
        jsonl: '原始 JSONL',
        alpaca: 'Alpaca',
        messages: '对话 JSONL',
        dpo: 'DPO JSONL',
        package: '数据与媒体 ZIP（图文推荐）',
        review_csv: '评测明细 CSV',
        review_jsonl: '评测明细 JSONL'
}
const exportFormats = computed(() => Object.fromEntries(Object.entries(formats).filter(([key]) =>
    can(key.startsWith('review_') ? 'reviews.export' : 'datasets.export'))))
const busy = ref(false),
    error = ref(''),
    notice = ref(''),
    drafts = ref([]),
    releases = ref([]),
    batches = ref([]),
    exports = ref([]),
    batch = ref(null),
    index = ref(0),
    conclusion = ref(''),
    comment = ref(''),
    tags = ref([]),
    baseline = ref(''),
    claimCount = ref(20)
const eligibleReviewers = ref([])
const selectedReviewers = ref([])
const assignmentPeopleReady = ref(false)
const assignmentPeopleError = ref('')
const assignmentPending = ref(false)
const assignmentMessage = ref('')
const assignmentFailure = ref('')
const assignmentModes = { average: '平均分配', manual: '手动分配' }
const assignmentMode = ref('average')
const assignmentCounts = ref({})
const reassignTo = ref('')
const reassignReason = ref('')
const assignedBatch = computed(() => batch.value?.assignment_mode === 'assigned')
const showAllReviewItems = ref(false)
const reviewItems = computed(() => {
    const items = batch.value?.items ?? []
    if (!assignedBatch.value || (canManageReviews.value && showAllReviewItems.value)) return items
    return items.filter(sample => sample.owner === user.value.id)
})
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
const allocationCountsByReviewer = computed(() =>
    new Map(allocationPlan.value.map(({ reviewer, count }) => [reviewer, count])))
const allocatedSampleCount = computed(() => allocationPlan.value.reduce(
    (total, { count }) => total + (typeof count === 'number' ? count : 0), 0))
const validAllocation = computed(() =>
    assignmentPeopleReady.value && allocatedSampleCount.value > 0 &&
    allocatedSampleCount.value <= (batch.value?.assignment?.unassigned ?? 0) &&
    allocationPlan.value.every(entry => Number.isInteger(entry.count) &&
        (assignmentMode.value === 'average' || entry.count > 0)))
const deletingBatchId = ref('')
const reviewListLoading = ref(false)
const reviewListLoaded = ref(false)
const reviewListError = ref('')
const reviewCreatePanel = ref(null)
const skipPending = ref(false)
const submitPending = ref(false)
const reviewConclusions = { pass: '通过', needs_changes: '需修改', reject: '拒绝' }
const needsReviewReason = computed(() => conclusion.value !== '' && conclusion.value !== 'pass')
const hasReviewTags = computed(() => Boolean(batch.value?.template.tags.length))
const showReviewTags = computed(() => hasReviewTags.value && (needsReviewReason.value || tags.value.length > 0))
const requiresReviewComment = computed(() => tags.value.includes('其他') || (needsReviewReason.value && !hasReviewTags.value))
const canSubmitReview = computed(() => Boolean(conclusion.value) &&
    (!needsReviewReason.value || !hasReviewTags.value || tags.value.length > 0) &&
    (!requiresReviewComment.value || Boolean(comment.value.trim())))
const reviewChoicesLoading = ref(false)
const reviewChoicesReady = ref(false)
const reviewChoicesError = ref('')
const reviewForm = ref({ source: tab.value === 'reviews' ? selectedSource : '', count: null, seed: '0', name: '' }),
    exportForm = ref({ source: tab.value === 'exports' ? selectedSource : '', batch: '', format: 'package', data_format: 'jsonl' }),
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
    item = computed(() => reviewItems.value[index.value]),
    owned = computed(
        () =>
            canReview.value && item.value?.owner === user.value.id &&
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
const formState = () => JSON.stringify([conclusion.value, comment.value, tags.value]),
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
        })[k] || k
function itemState(sample) {
    if (sample.status === 'submitted') return result(sample.decision?.conclusion)
    if (assignedBatch.value) {
        if (!sample.owner) return '待分配'
        if (sample.owner === user.value.id) return sample.skipped ? '稍后处理' : ''
        if (needsReassignment(sample.owner)) return '待改派'
        return sample.skipped ? '稍后处理' : reviewerName(sample.owner)
    }
    if (sample.status === 'claimed') return sample.owner === user.value.id ? '我已领取' : '已被领取'
    return sample.skipped ? '稍后处理' : '待领取'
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
    if (batchId.value) {
        if (!discard()) return
        return action(() => openRaw(batchId.value))
    }
    if (tab.value === 'reviews' && reviewCreatePanel.value?.open) loadReviewChoices()
    return refresh()
}
async function refresh() {
    if (!pageAllowed.value) return
    if (batchId.value) return action(() => openRaw(batchId.value))
    if (tab.value === 'reviews') return loadReviewBatches()

    await action(async () => {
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
        eligibleReviewers.value = await request(`/team/projects/${project.value.id}/reviewers`)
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
        assignmentPending.value = true
        assignmentMessage.value = ''
        assignmentFailure.value = ''
        try {
            await request(`/api/v1/team-data/reviews/${id}/assign`, plan)
            assignmentMessage.value = successMessage
            await openRaw(id)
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
            scoring_mode: 'quick',
            assignment_mode: 'assigned',
            request_id: uuid()
        })
        await router.push({ name: 'review-batch', params: { batchId: r.id } })
    })
}
async function openRaw(id) {
    const sameBatch = batch.value?.id === id
    const selectedId = sameBatch ? item.value?.id : undefined
    const position = sameBatch ? index.value : 0
    batch.value = await request(`/api/v1/team-data/reviews/${id}`)
    if (!sameBatch) {
        showAllReviewItems.value = false
        assignmentMessage.value = ''
        assignmentFailure.value = ''
        selectedReviewers.value = []
        assignmentCounts.value = {}
    }
    restoreSamplePosition(selectedId, position)
    if (canManageReviews.value && batch.value.assignment) loadAssignmentPeople()
}
function loadItem() {
    reassignTo.value = ''
    reassignReason.value = ''
    const d = item.value?.decision || item.value?.saved || {}
    conclusion.value = d.conclusion || ''
    comment.value = d.comment || ''
    tags.value = d.tags || []
    baseline.value = formState()
}
function restoreSamplePosition(id, fallback = 0) {
    const position = reviewItems.value.findIndex(sample => sample.id === id)
    index.value = position >= 0 ? position : Math.min(fallback, Math.max(0, reviewItems.value.length - 1))
    loadItem()
}
function toggleReviewItems() {
    if (busy.value || !discard()) return
    const selectedId = item.value?.id
    showAllReviewItems.value = !showAllReviewItems.value
    restoreSamplePosition(selectedId)
}
function selectItem(n) {
    if (busy.value || !discard()) return
    index.value = n
    loadItem()
}
function decision() {
    return {
        conclusion: conclusion.value,
        comment: comment.value,
        tags: tags.value
    }
}
async function itemRaw(operation, extra = {}) {
    const position = index.value
    const id = batch.value.id
    const sample = item.value
    const summaryQuery = operation === 'submit' ? '?include_summary=true' : ''
    const updated = await request(`/api/v1/team-data/reviews/${id}/items/${sample.id}/${operation}${summaryQuery}`, {
        version: sample.version,
        request_id: uuid(),
        ...extra
    })
    if (operation === 'save' || operation === 'submit') {
        const items = batch.value.items
        const refreshedItem = operation === 'submit' ? updated.item : updated
        items[items.findIndex(entry => entry.id === sample.id)] = refreshedItem
        if (operation === 'submit') {
            Object.assign(batch.value, updated.batch)
        } else {
            batch.value.summary.skipped += Number(Boolean(updated.skipped)) - Number(Boolean(sample.skipped))
        }
    } else {
        batch.value = await request(`/api/v1/team-data/reviews/${id}`)
    }
    restoreSamplePosition(sample.id, position)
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
    const items = reviewItems.value
    const current = index.value
    const eligible = (sample, n) => n !== current && sample.owner === user.value.id &&
        sample.status === 'claimed' && !sample.skipped
    let next = items.findIndex((sample, n) => n > current && eligible(sample, n))
    if (next < 0) next = items.findIndex(eligible)
    if (next < 0) return false
    index.value = next
    loadItem()
    return true
}
async function skipReview() {
    if (!owned.value) return
    await action(async () => {
        skipPending.value = true
        try {
            await itemRaw('save', { draft: { ...item.value.saved, ...decision() }, skipped: true })
            advanceToPending()
            notice.value = '已标记稍后处理。'
        } finally {
            skipPending.value = false
        }
    })
}
async function submit() {
    if (!owned.value || !canSubmitReview.value) return
    await action(async () => {
        submitPending.value = true
        try {
            await itemRaw('submit', { ...decision(), scoring_mode: 'quick' })
            notice.value = advanceToPending() ? '评测已提交。' : '评测已提交，当前没有其他待评测样本。'
        } finally {
            submitPending.value = false
        }
    })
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
    if (busy.value) return
    if (!window.confirm(`删除「${b.name}」及其评测记录？此操作无法撤销。`)) return
    await action(async () => {
        deletingBatchId.value = b.id
        try {
            await request(`/api/v1/team-data/reviews/${b.id}`, {
                version: b.version,
                discard_decisions: b.status === 'closed'
            }, 'DELETE')
            batches.value = batches.value.filter(batch => batch.id !== b.id)
            notice.value = '批次已删除。'
        } finally {
            deletingBatchId.value = ''
        }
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
const beforeLeave = (e) => {
    if (dirty.value) {
        e.preventDefault()
        e.returnValue = ''
    }
}
const workspaceLeave = event => { if (!discard()) event.preventDefault() }
let removeRouteGuard
onMounted(() => {
    window.addEventListener('dataflow-before-workspace-change', workspaceLeave)
    window.addEventListener('beforeunload', beforeLeave)
    removeRouteGuard = router.beforeEach((to, from) => to.fullPath === from.fullPath || discard())
    if (batchId.value) workspace.value?.scrollIntoView({ block: 'start' })
    if (reviewCreatePanel.value?.open) loadReviewChoices()
    refresh()
})
onBeforeUnmount(() => {
    removeRouteGuard?.()
    window.removeEventListener('beforeunload', beforeLeave)
    window.removeEventListener('dataflow-before-workspace-change', workspaceLeave)
})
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
.header-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
}
.back-to-batches {
    padding: 7px 12px;
    border: 1px solid var(--team-border);
    border-radius: 6px;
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
.warn {
    color: #966526;
    background: #fff4df;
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
.assignment-form {
    display: grid;
    gap: 14px;
    margin-top: 18px;
}
.assignment-form fieldset {
    min-width: 0;
    padding: 0;
    margin: 0;
    border: 0;
}
.assignment-heading,
.assignment-selection,
.assignment-footer {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 12px;
}
.assignment-selection button {
    padding: 3px 9px;
}
.assignment-modes {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 4px;
}
.assignment-modes label {
    position: relative;
    display: inline-flex;
    padding: 4px 10px;
    margin: 0;
    border: 1px solid var(--team-border);
    border-radius: 6px;
    cursor: pointer;
}
.assignment-sr-only,
.assignment-modes input {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    clip-path: inset(50%);
    overflow: hidden;
    white-space: nowrap;
}
.assignment-modes label:focus-within,
.reviewer-option:focus-within {
    outline: 2px solid var(--team-accent);
    outline-offset: 2px;
}
.reviewer-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
    gap: 8px;
    max-height: 285px;
    overflow: auto;
    padding: 3px;
    margin-top: 8px;
}
.reviewer-option {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    min-height: 42px;
    padding: 0 9px;
    border: 1px solid var(--team-border);
    border-radius: 7px;
}
.reviewer-option label {
    display: flex;
    flex: 1;
    align-items: center;
    gap: 8px;
    min-width: 0;
    padding: 8px 0;
    margin: 0;
    cursor: pointer;
}
.reviewer-option label span {
    overflow-wrap: anywhere;
}
.reviewer-option input[type='checkbox'] {
    flex: 0 0 16px;
    width: 16px;
    height: 16px;
    padding: 0;
    accent-color: var(--team-accent);
}
.assignment-modes .is-selected,
.reviewer-option.is-selected {
    border-color: var(--team-accent);
    background: color-mix(in srgb, var(--team-accent) 8%, var(--team-panel));
}
.reviewer-count {
    color: var(--team-accent);
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
}
.reviewer-quantity {
    flex: 0 0 72px;
    width: 72px;
    padding: 4px 6px;
}
.assignment-footer {
    border-top: 1px solid var(--team-border);
    padding-top: 12px;
}
.progress-summary {
    color: var(--team-muted);
    margin-inline-start: 12px;
}
.review-progress-table {
    margin-top: 12px;
    overflow-x: auto;
}
.review-progress-table th {
    white-space: nowrap;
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
.review-fields > .tag-options {
    margin-top: 8px;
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
}
</style>

<style scoped>.context-frame{width:100%;height:280px;border:1px solid var(--team-border);border-radius:6px;background:white;margin:10px 0}</style>

<style scoped>.table-wrap table{min-width:760px}.table-wrap th,.table-wrap td button{white-space:nowrap}</style>
