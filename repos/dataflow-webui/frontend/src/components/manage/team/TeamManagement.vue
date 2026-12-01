<template>
    <section class="team-management">
        <header class="page-header">
            <div>
                <small v-if="project">{{ project.name }}</small>
                <h1>{{ user.admin || canAudit ? '成员与权限' : '我的账号' }}</h1>
                <p>{{ user.admin ? '管理成员、项目授权、权限模板和关键操作记录。' : '查看账号信息和各项目的权限。' }}</p>
            </div>
            <div class="actions" v-if="user.admin || canAudit">
                <button type="button" :disabled="busy" @click="refresh">刷新</button>
                <button v-if="user.admin && tab === 'members'" type="button" class="primary" :disabled="busy" @click="openDialog('create')">＋ 新建成员</button>
                <button v-if="user.admin && tab === 'projects'" type="button" class="primary" :disabled="busy" @click="openDialog('project')">＋ 新建项目</button>
                <button v-if="user.admin && tab === 'templates'" type="button" class="primary" :disabled="busy" @click="openDialog('template')">＋ 新建模板</button>
            </div>
        </header>

        <nav v-if="tabs.length > 1" class="tabs" aria-label="成员与权限">
            <button v-for="item in tabs" :key="item.id" type="button" :class="{ selected: tab === item.id }"
                :aria-current="tab === item.id ? 'page' : undefined" @click="tab = item.id">{{ item.label }}</button>
        </nav>
        <p v-if="error && !dialogMode" role="alert" class="team-error feedback">{{ error }}</p>
        <p v-if="notice && !dialogMode" role="status" class="feedback">{{ notice }}</p>
        <template v-if="tab === 'members' && user.admin">
            <div class="filters">
                <label>搜索成员<input v-model.trim="search" type="search" placeholder="账号名称或标识" /></label>
                <label>授权项目<select v-model="projectFilter">
                    <option value="">全部项目</option>
                    <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option>
                </select></label>
                <label>账号类型<select v-model="typeFilter"><option value="">全部类型</option><option value="admin">管理员</option><option value="user">用户</option></select></label>
                <span>{{ filteredUsers.length }} 位成员</span>
            </div>
            <div class="table-panel">
                <table>
                    <thead><tr><th scope="col">账号</th><th scope="col">类型</th><th scope="col">状态</th><th scope="col">授权项目</th><th scope="col">操作</th></tr></thead>
                    <tbody>
                        <tr v-for="member in filteredUsers" :key="member.id">
                            <td><strong>{{ member.name }}</strong><small v-if="!member.admin" class="account-id">{{ member.id }}</small></td>
                            <td><span class="tag" :class="{ accent: member.admin }">{{ member.admin ? '管理员' : '用户' }}</span></td>
                            <td><span class="tag status" :class="{ enabled: member.enabled && !member.needs_password }">{{ member.enabled ? member.needs_password ? '待设置密码' : '可用' : '已禁用' }}</span></td>
                            <td><div class="project-tags"><span v-for="p in memberProjects(member.id)" :key="p.id" class="tag">{{ p.name }}</span><small v-if="!memberProjects(member.id).length">未分配</small></div></td>
                            <td><small v-if="member.protected || member.admin">{{ member.admin ? '系统管理员' : '系统保留账号' }}</small><div v-else class="actions member-actions">
                                <button type="button" :disabled="busy || !projects.length" @click="openDialog('permissions', member)">配置权限</button>
                                <button type="button" :disabled="busy" @click="openDialog('reset', member)">重置密码</button>
                                <button type="button" :class="{ danger: member.enabled }" :disabled="busy" @click="toggleUser(member)">{{ member.enabled ? '禁用' : '启用' }}</button>
                                <button type="button" class="danger" :disabled="busy" @click="deleteMember(member)">删除</button>
                            </div></td>
                        </tr>
                    </tbody>
                </table>
                <p v-if="!filteredUsers.length" class="empty">{{ busy ? '正在加载…' : '没有匹配的成员。' }}</p>
            </div>
        </template>

        <section v-if="tab === 'projects' && user.admin" class="project-grid" aria-label="项目列表">
            <article v-for="p in projects" :key="p.id" class="card project-card">
                <div class="project-title"><h2>{{ p.name }}</h2><span v-if="p.id === project?.id" class="tag accent">当前项目</span></div>
                <small class="account-id">{{ p.id }}</small>
                <p>{{ (membersByProject[p.id] || []).filter(hasGrant).length }} 位授权成员</p>
                <button v-if="p.id !== project?.id" type="button" :disabled="busy" @click="adminEnter(p)">以管理员身份进入</button>
            </article>
            <p v-if="!projects.length" class="empty">{{ busy ? '正在加载…' : '暂无项目。' }}</p>
        </section>

        <div v-if="tab === 'templates' && user.admin" class="table-panel">
            <table>
                <thead><tr><th scope="col">模板名称</th><th scope="col">勾选权限</th><th scope="col">操作</th></tr></thead>
                <tbody>
                    <tr v-for="template in permissionCatalog.template_entries" :key="template.id">
                        <td><strong class="template-name">{{ template.name }}</strong></td>
                        <td>{{ template.permissions.length }} 项</td>
                        <td><div class="actions">
                            <button type="button" :disabled="busy" @click="openDialog('template', template)">编辑</button>
                            <button type="button" class="danger" :disabled="busy" @click="deleteTemplate(template)">删除</button>
                        </div></td>
                    </tr>
                </tbody>
            </table>
            <p v-if="!permissionCatalog.template_entries?.length" class="empty">{{ busy ? '正在加载…' : '暂无权限模板。' }}</p>
        </div>

        <template v-if="tab === 'audit' && (user.admin || canAudit)">
            <div class="filters">
                <label>筛选记录<input v-model.trim="auditSearch" type="search" placeholder="操作人、动作或目标对象" /></label>
                <label>动作<select v-model="auditAction"><option value="">全部动作</option><option v-for="name in auditActions" :key="name">{{ name }}</option></select></label>
                <span>{{ project?.name || '未进入项目' }}</span>
            </div>
            <div class="table-panel">
                <table>
                    <thead><tr><th scope="col">时间</th><th scope="col">操作人</th><th scope="col">动作</th><th scope="col">目标对象</th><th scope="col">详情</th></tr></thead>
                    <tbody><tr v-for="record in filteredAudit" :key="record.id">
                        <td>{{ new Date(record.time * 1000).toLocaleString() }}</td>
                        <td>{{ record.actor_name || userName(record.actor) }}</td><td>{{ record.action }}</td>
                        <td>{{ record.object_name || userName(record.object) }}</td><td>{{ record.result || '—' }}</td>
                    </tr></tbody>
                </table>
                <p v-if="!filteredAudit.length" class="empty">{{ busy ? '正在加载…' : canAudit ? '没有匹配的操作记录。' : '请先进入有审计权限的项目。' }}</p>
            </div>
        </template>

        <div v-if="tab === 'security'" :class="{ 'account-layout': !user.admin }">
            <section v-if="!user.admin" class="card account-profile">
                <span class="account-avatar" aria-hidden="true">{{ accountInitial }}</span>
                <div>
                    <h2>账号名称</h2>
                    <p>{{ user.name }}</p>
                </div>
            </section>

            <section v-if="!user.admin" class="card account-permissions">
                <h2>项目权限</h2>
                <p v-if="!accountProjects.length" class="account-empty">暂无项目授权，请联系管理员分配权限。</p>
                <article v-for="entry in accountProjects" :key="entry.id" class="account-project">
                    <div class="account-project-title">
                        <h3>{{ entry.name }}</h3>
                        <span v-if="entry.id === project?.id" class="tag accent">当前项目</span>
                    </div>
                    <dl v-if="entry.groups.length" class="account-grants">
                        <div v-for="group in entry.groups" :key="group.name">
                            <dt>{{ group.name }}</dt>
                            <dd class="project-tags">
                                <span v-for="label in group.labels" :key="label" class="tag">{{ label }}</span>
                            </dd>
                        </div>
                    </dl>
                    <p v-else class="account-empty">暂无可显示的权限。</p>
                </article>
            </section>

            <section class="card security">
                <h2>修改我的密码</h2>
                <form @submit.prevent="changePassword">
                    <label>当前密码<input v-model="currentPassword" type="password" autocomplete="current-password" required /></label>
                    <label>新密码<input v-model="newPassword" type="password" autocomplete="new-password" minlength="12" required /></label>
                    <button class="primary" :disabled="busy">保存并重新登录</button>
                </form>
            </section>
        </div>

        <dialog ref="dialog" class="editor" :class="{ drawer: !['project', 'reset'].includes(dialogMode) }" aria-labelledby="editor-title"
            @close="closeDialog" @cancel="busy && $event.preventDefault()">
            <form v-if="dialogMode" class="editor-form" @submit.prevent="submitDialog">
                <div class="editor-header"><h2 id="editor-title">{{ dialogTitle }}</h2>
                    <button type="button" class="close-button" aria-label="关闭" :disabled="busy" @click="dialog.close()">×</button>
                </div>
                <div class="editor-body">
                    <p v-if="error" role="alert" class="team-error feedback">{{ error }}</p>
                    <label v-if="dialogMode === 'create'">账号名称<input v-model.trim="accountName" maxlength="120" autocomplete="off" required /></label>
                    <div v-if="dialogMode === 'create' || dialogMode === 'reset'" class="editor-password">
                        <p v-if="dialogMode === 'reset'">为「{{ editingMember?.name }}」设置新密码。保存后该成员需要重新登录。</p>
                        <label>{{ dialogMode === 'create' ? '初始密码' : '新密码' }}
                            <input v-model="memberPassword" type="password" autocomplete="new-password" minlength="12" maxlength="1024" required />
                        </label>
                        <label>确认密码<input v-model="confirmPassword" type="password" autocomplete="new-password" minlength="12" maxlength="1024" required /></label>
                    </div>
                    <template v-if="dialogMode === 'project'">
                        <label>项目名称<input v-model.trim="projectName" maxlength="120" required /></label>
                    </template>
                    <template v-else-if="dialogMode === 'template'">
                        <label>模板名称<input v-model.trim="templateName" maxlength="60" required /></label>
                        <PermissionPicker v-model="selectedPermissions" :catalog="permissionCatalog" />
                    </template>
                    <template v-else-if="dialogMode === 'create' || dialogMode === 'permissions'">
                        <div v-if="dialogMode === 'permissions'" class="editor-member"><small>配置账号</small><strong>{{ editingMember?.name }}</strong></div>
                        <fieldset class="project-grants">
                            <legend>授权项目（可多选）</legend>
                            <small>{{ dialogMode === 'create' ? '可分别配置每个项目的权限，也可以稍后分配。' : '点击已勾选的项目配置权限，取消勾选可撤销该项目授权。' }}</small>
                            <div v-for="p in projects" :key="p.id" class="project-grant-row">
                                <label>
                                    <input type="checkbox" :checked="grantedProjects.includes(p.id)" :disabled="busy"
                                        @change="toggleProject(p.id, $event.target.checked)" />
                                    {{ p.name }}
                                </label>
                                <button v-if="grantedProjects.includes(p.id)" type="button" :class="{ selected: permissionProject === p.id }"
                                    :aria-pressed="permissionProject === p.id" @click="permissionProject = p.id">
                                    {{ permissionProject === p.id ? '正在配置' : '配置权限' }} · {{ projectDrafts[p.id].length }} 项
                                </button>
                            </div>
                            <p v-if="!projects.length">暂无可授权项目。</p>
                        </fieldset>
                        <template v-if="permissionProject">
                            <strong>正在配置「{{ projects.find(p => p.id === permissionProject)?.name }}」</strong>
                            <PermissionPicker :key="permissionProject" v-model="projectDrafts[permissionProject]" :catalog="permissionCatalog" />
                        </template>
                    </template>
                </div>
                <footer class="editor-footer">
                    <button type="button" :disabled="busy" @click="dialog.close()">取消</button>
                    <button class="primary" :disabled="busy">{{ dialogAction }}</button>
                </footer>
            </form>
        </dialog>
    </section>
</template>

<script setup>
import { computed, inject, nextTick, ref, watch } from 'vue'
import { request } from './client'
import PermissionPicker from './PermissionPicker.vue'

const workspace = inject('teamWorkspace')
const { user, project } = workspace
const canAudit = computed(() => project.value?.permissions?.includes('project.audit') ?? false)
const accountInitial = computed(() => Array.from(user.value.name ?? '')[0]?.toUpperCase())
const accountProjects = computed(() => {
    const catalog = Object.entries(user.value.permission_groups ?? {})
    return (user.value.projects ?? []).map(entry => {
        const granted = new Set(entry.permissions)
        const groups = catalog.map(([name, capabilities]) => ({
            name,
            labels: Object.entries(capabilities)
                .filter(([permission]) => granted.has(permission))
                .map(([, label]) => label)
        })).filter(group => group.labels.length)
        return { id: entry.id, name: entry.name, groups }
    })
})
const tabs = computed(() => [
    ...(user.value.admin ? [
        { id: 'members', label: '成员列表' },
        { id: 'projects', label: '项目管理' },
        { id: 'templates', label: '权限模板' }
    ] : []),
    ...(user.value.admin || canAudit.value ? [{ id: 'audit', label: '操作记录' }] : []),
    { id: 'security', label: user.value.admin ? '账号安全' : '我的账号' }
])
const tab = ref(user.value.admin ? tabs.value[0].id : 'security')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const users = ref([])
const projects = ref([])
const membersByProject = ref({})
const permissionCatalog = ref({ groups: {}, templates: {} })
const audit = ref([])
const search = ref('')
const projectFilter = ref('')
const typeFilter = ref('')
const auditSearch = ref('')
const auditAction = ref('')
const memberPassword = ref('')
const confirmPassword = ref('')
const currentPassword = ref('')
const newPassword = ref('')
const dialog = ref(null)
const dialogMode = ref('')
const accountName = ref('')
const projectName = ref('')
const templateName = ref('')
const editingTemplate = ref(null)
const permissionProject = ref('')
const grantedProjects = ref([])
const projectDrafts = ref({})
const originalGrants = ref({})
const editingMember = ref(null)
const selectedPermissions = ref([])

const hasGrant = member => Boolean(member.effective_permissions?.length || member.permissions?.length)
const memberProjects = id => projects.value.filter(p =>
    membersByProject.value[p.id]?.some(member => member.user === id && hasGrant(member)))
const userName = id => users.value.find(member => member.id === id)?.name || id
const includes = (needle, ...values) => values.some(value => String(value ?? '').toLowerCase().includes(needle.toLowerCase()))
const filteredUsers = computed(() => users.value.filter(member =>
    includes(search.value, member.name, member.id) &&
    (!projectFilter.value || memberProjects(member.id).some(p => p.id === projectFilter.value)) &&
    (!typeFilter.value || (member.admin ? 'admin' : 'user') === typeFilter.value)))
const auditActions = computed(() => [...new Set(audit.value.map(record => record.action))].sort())
const filteredAudit = computed(() => audit.value.filter(record =>
    (!auditAction.value || auditAction.value === record.action) &&
    includes(auditSearch.value, record.actor, record.actor_name || userName(record.actor), record.action,
        record.object, record.object_name || userName(record.object))))
const dialogTitle = computed(() => ({
    create: '新建成员', reset: '重置密码', permissions: '配置权限', project: '新建项目',
    template: editingTemplate.value ? '编辑权限模板' : '新建权限模板'
})[dialogMode.value])
const dialogAction = computed(() => ({
    create: '创建账号', reset: '保存新密码', permissions: '保存权限', project: '创建项目', template: '保存模板'
})[dialogMode.value])
const templateEndpoint = '/team/permissions/templates'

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

async function loadDirectory() {
    const [accounts, availableProjects, catalog] = await Promise.all([
        request('/team/users'), request('/team/admin/projects'), request('/team/permissions')
    ])
    const memberships = await Promise.all(availableProjects.map(async p =>
        [p.id, await request(`/team/projects/${encodeURIComponent(p.id)}/members`)]))
    users.value = accounts
    projects.value = availableProjects
    permissionCatalog.value = catalog
    membersByProject.value = Object.fromEntries(memberships)
    if (!availableProjects.some(p => p.id === projectFilter.value)) projectFilter.value = ''
}

async function refresh() {
    await action(async () => {
        if (user.value.admin) await loadDirectory()
        audit.value = canAudit.value ? await request(`/team/audit?project=${encodeURIComponent(project.value.id)}`) : []
        if (!auditActions.value.includes(auditAction.value)) auditAction.value = ''
    })
}

async function openDialog(mode, entry = null) {
    error.value = ''
    notice.value = ''
    accountName.value = ''
    memberPassword.value = ''
    confirmPassword.value = ''
    projectName.value = ''
    editingMember.value = entry
    editingTemplate.value = mode === 'template' ? entry : null
    templateName.value = editingTemplate.value?.name || ''
    dialogMode.value = mode
    if (mode === 'template') selectedPermissions.value = [...(editingTemplate.value?.permissions || [])]
    if (mode === 'create' || mode === 'permissions') {
        originalGrants.value = Object.fromEntries(projects.value.map(p => {
            const member = membersByProject.value[p.id]?.find(row => row.user === editingMember.value?.id)
            return [p.id, { permissions: member?.permissions || [], version: member?.version || 0 }]
        }))
        projectDrafts.value = Object.fromEntries(projects.value.map(p => [p.id, [...originalGrants.value[p.id].permissions]]))
        grantedProjects.value = projects.value.filter(p => projectDrafts.value[p.id].length).map(p => p.id)
        const preferred = projectFilter.value || project.value?.id
        permissionProject.value = grantedProjects.value.includes(preferred) ? preferred : grantedProjects.value[0] || ''
    }
    await nextTick()
    dialog.value.showModal()
}

function closeDialog() {
    dialogMode.value = ''
    editingMember.value = null
    memberPassword.value = ''
    confirmPassword.value = ''
    editingTemplate.value = null
    error.value = ''
}

function toggleProject(id, checked) {
    if (checked) {
        grantedProjects.value.push(id)
        permissionProject.value = id
    } else {
        grantedProjects.value = grantedProjects.value.filter(pid => pid !== id)
        if (permissionProject.value === id) permissionProject.value = grantedProjects.value[0] || ''
    }
}

function collectGrants() {
    const incomplete = projects.value.find(p => grantedProjects.value.includes(p.id) && !projectDrafts.value[p.id].length)
    if (incomplete) {
        permissionProject.value = incomplete.id
        throw new Error(`请为「${incomplete.name}」勾选权限，或取消勾选该项目。`)
    }
    return projects.value.flatMap(p => {
        const original = originalGrants.value[p.id]
        const permissions = grantedProjects.value.includes(p.id) ? projectDrafts.value[p.id] : []
        const same = permissions.length === original.permissions.length &&
            permissions.every(grant => original.permissions.includes(grant))
        return same ? [] : [{ project: p.id, permissions, version: original.version }]
    })
}

async function submitDialog() {
    await action(async () => {
        const mode = dialogMode.value
        if ((mode === 'create' || mode === 'reset') && memberPassword.value !== confirmPassword.value) {
            throw new Error('两次输入的密码不一致。')
        }
        if (mode === 'template') {
            const template = editingTemplate.value
            const path = template ? `${templateEndpoint}/${encodeURIComponent(template.id)}` : templateEndpoint
            permissionCatalog.value = await request(path, {
                name: templateName.value,
                permissions: selectedPermissions.value,
                version: template?.version
            }, template ? 'PUT' : 'POST')
            dialog.value.close()
            notice.value = '权限模板已保存。'
            return
        } else if (mode === 'create') {
            await request('/team/users', {
                name: accountName.value, password: memberPassword.value, project_grants: collectGrants()
            })
        } else if (mode === 'reset') {
            const uid = encodeURIComponent(editingMember.value.id)
            await request(`/team/users/${uid}/password`, { password: memberPassword.value }, 'PUT')
        } else if (mode === 'permissions') {
            const uid = encodeURIComponent(editingMember.value.id)
            await request(`/team/users/${uid}/project-grants`, {
                project_grants: collectGrants()
            }, 'PUT')
        } else if (mode === 'project') {
            await request('/team/projects', { name: projectName.value })
        }
        dialog.value.close()
        notice.value = ({ create: '账号已创建，可使用设置的密码登录。', reset: '密码已重置。', permissions: '项目权限已保存。', project: '项目已创建。' })[mode]
        await loadDirectory()
        if (mode === 'project' || mode === 'permissions') await workspace.refresh()
    })
}

async function deleteTemplate(template) {
    if (!window.confirm(`删除权限模板「${template.name}」？已保存的项目授权仍然有效。`)) return
    await action(async () => {
        const path = `${templateEndpoint}/${encodeURIComponent(template.id)}?version=${template.version}`
        permissionCatalog.value = await request(path, undefined, 'DELETE')
        notice.value = '权限模板已删除。'
    })
}

async function toggleUser(member) {
    if (member.enabled && !window.confirm(`禁用「${member.name}」？其现有登录会话会失效。`)) return
    await action(async () => {
        await request(`/team/users/${encodeURIComponent(member.id)}/enabled`, { enabled: !member.enabled })
        users.value = await request('/team/users')
        notice.value = member.enabled ? '账号已禁用。' : '账号已启用。'
    })
}

async function deleteMember(member) {
    if (!window.confirm(`删除成员「${member.name}」？其项目授权将被移除，登录会话会失效。已经提交的评测和历史操作记录会保留。此操作无法撤销。`)) return
    await action(async () => {
        await request(`/team/users/${encodeURIComponent(member.id)}`, undefined, 'DELETE')
        users.value = users.value.filter(account => account.id !== member.id)
        membersByProject.value = Object.fromEntries(Object.entries(membersByProject.value)
            .map(([projectId, members]) => [projectId, members.filter(account => account.user !== member.id)]))
        notice.value = '成员已删除。'
    })
}

async function adminEnter(p) {
    if (!window.confirm(`以管理员身份进入「${p.name}」？此操作会记录到审计日志。`)) return
    await action(async () => {
        await request(`/team/admin/projects/${encodeURIComponent(p.id)}/enter`, {})
        window.location.reload()
    })
}

async function changePassword() {
    await action(async () => {
        await request('/team/password', { current: currentPassword.value, password: newPassword.value })
        window.location.reload()
    })
}

watch(tabs, values => {
    if (!values.some(value => value.id === tab.value)) tab.value = values[0].id
})
watch([() => project.value?.id, canAudit, () => user.value.admin], refresh, { immediate: true })
</script>

<style scoped>
.team-management {
    width: 100%; max-width: 1440px; min-width: 0; margin: 0 auto;
    padding: 34px 40px 70px; overflow: auto; font-size: 14px; line-height: 1.55;
}
.page-header { display: flex; justify-content: space-between; align-items: center; gap: 16px; margin-bottom: 24px; }
.page-header h1 { font-size: 28px; font-weight: 650; margin: 4px 0; }
.page-header p, small, .filters > span { color: var(--team-muted); }
h2 { font-size: 17px; margin: 0; }
.actions, .tabs { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.template-name { overflow-wrap: anywhere; }
.tabs { border-bottom: 1px solid var(--team-border); padding-bottom: 12px; margin-bottom: 22px; }
.tabs button { border-color: transparent; border-radius: 8px; white-space: nowrap; }
.filters { display: flex; align-items: end; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.filters label { min-width: 160px; }
.filters label:first-child { min-width: min(260px, 100%); }
.filters > span { margin-left: auto; padding: 8px 0; }
label { display: grid; gap: 6px; font-size: 13px; }
input, select { min-width: 0; width: 100%; }
input { font: inherit; color: inherit; background: var(--team-panel); border: 1px solid var(--team-border); border-radius: 8px; padding: 8px 12px; min-height: 37px; }
button { white-space: nowrap; }
button:disabled { opacity: .55; cursor: default; }
.table-panel, .card { background: var(--team-panel); border: 1px solid var(--team-border); border-radius: 10px; }
.table-panel { overflow: auto; }
table { width: 100%; min-width: 680px; border-collapse: collapse; text-align: left; }
th, td { padding: 13px 16px; border-bottom: 1px solid var(--team-border); }
th { color: var(--team-muted); background: color-mix(in srgb, var(--team-border) 22%, var(--team-panel)); font-size: 12px; font-weight: 600; white-space: nowrap; }
tbody tr:last-child td { border-bottom: 0; }
td { overflow-wrap: anywhere; }
.account-id { display: block; margin-top: 2px; overflow-wrap: anywhere; }
.project-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.tag { display: inline-flex; align-items: center; gap: 5px; padding: 3px 8px; border-radius: 6px; background: color-mix(in srgb, var(--team-border) 45%, var(--team-panel)); color: var(--team-muted); font-size: 12px; white-space: nowrap; }
.tag.accent { color: var(--team-accent); background: color-mix(in srgb, var(--team-accent) 11%, var(--team-panel)); }
.status::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.status.enabled { color: #267455; background: color-mix(in srgb, #35966a 12%, var(--team-panel)); }
.danger { color: #b23d36; border-color: transparent; background: color-mix(in srgb, #b23d36 9%, var(--team-panel)); }
.project-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(240px, 100%), 1fr)); gap: 16px; }
.card { padding: 22px; }
.project-title { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.project-card p { margin: 16px 0; }
.account-layout {
    display: grid; grid-template-columns: minmax(240px, 320px) minmax(0, 1fr);
    grid-template-areas: "profile permissions" "password permissions";
    grid-template-rows: auto 1fr; gap: 16px; align-items: start; max-width: 1080px;
}
.account-profile { grid-area: profile; display: flex; align-items: center; gap: 14px; }
.account-avatar {
    display: grid; place-items: center; flex: none; width: 44px; height: 44px;
    border-radius: 12px; background: color-mix(in srgb, var(--team-accent) 13%, var(--team-panel));
    color: var(--team-accent); font-size: 20px; font-weight: 650;
}
.account-profile h2 { color: var(--team-muted); font-size: 13px; font-weight: 500; }
.account-profile p { margin: 2px 0 0; font-size: 20px; font-weight: 650; overflow-wrap: anywhere; }
.account-permissions { grid-area: permissions; min-width: 0; }
.account-project { border-top: 1px solid var(--team-border); margin-top: 16px; padding-top: 16px; }
.account-project-title { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.account-project-title h3 { margin: 0; font-size: 15px; overflow-wrap: anywhere; }
.account-grants { display: grid; gap: 10px; margin: 12px 0 0; }
.account-grants > div { display: grid; grid-template-columns: minmax(0, 9em) minmax(0, 1fr); align-items: baseline; gap: 8px; }
.account-grants dt { color: var(--team-muted); }
.account-grants dd { margin: 0; }
.account-empty { margin: 12px 0 0; color: var(--team-muted); }
.account-layout .security { grid-area: password; max-width: none; margin: 0; }
@media (max-width: 1000px) {
    .account-layout { grid-template-columns: minmax(0, 1fr); grid-template-areas: "profile" "permissions" "password"; grid-template-rows: auto; }
}
@media (max-width: 480px) {
    .account-grants > div { grid-template-columns: minmax(0, 1fr); gap: 4px; }
}
.security { max-width: 480px; margin-inline: auto; }
.security form { display: grid; gap: 14px; margin-top: 18px; }
.security button { justify-self: start; }
.empty { padding: 28px; text-align: center; color: var(--team-muted); }
.feedback { padding: 12px 16px; margin: 12px 0; background: color-mix(in srgb, var(--team-accent) 7%, var(--team-panel)); border-radius: 8px; overflow-wrap: anywhere; }
.editor { padding: 0; border: 1px solid var(--team-border); border-radius: 12px; background: var(--team-panel); color: inherit; width: min(440px, calc(100% - 24px)); margin: auto; max-height: calc(100% - 24px); }
.editor.drawer { inset: 0 0 0 auto; margin: 0; width: min(740px, 100%); height: 100%; max-width: none; max-height: none; border-radius: 12px 0 0 12px; }
.editor::backdrop { background: rgba(22, 30, 48, .42); }
.editor-form { display: flex; flex-direction: column; max-height: calc(100dvh - 26px); }
.drawer .editor-form { height: 100%; max-height: 100%; }
.editor-header, .editor-footer { display: flex; align-items: center; padding: 16px 24px; flex-shrink: 0; gap: 8px; }
.editor-header { justify-content: space-between; border-bottom: 1px solid var(--team-border); }
.editor-footer { justify-content: flex-end; border-top: 1px solid var(--team-border); }
.editor-body { padding: 20px 24px; overflow: auto; flex: 1; }
.editor-password { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr)); gap: 12px; margin-top: 12px; }
.editor-password p { grid-column: 1 / -1; }
.editor-member { display: grid; gap: 4px; overflow-wrap: anywhere; }
.project-grants { margin: 18px 0; padding: 12px; border: 1px solid var(--team-border); border-radius: 8px; min-width: 0; }
.project-grants legend { font-weight: 600; padding-inline: 4px; }
.project-grant-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 42px; }
.project-grant-row label { display: flex; align-items: center; gap: 8px; overflow-wrap: anywhere; }
.project-grant-row input { appearance: auto; width: 16px; height: 16px; flex: none; accent-color: var(--team-accent); }
.project-grant-row button { flex: none; }
.close-button { font-size: 19px; line-height: 1; }
@media (max-width: 720px) { .team-management { padding: 24px 16px; } .page-header { flex-wrap: wrap; } .editor-body, .editor-header, .editor-footer { padding-inline: 16px; } }
</style>
