const modules = {
    '/m': 'workflow.view',
    '/m/materials': 'sources.view',
    '/m/training-datasets': 'datasets.view',
    '/m/training': 'training.view',
    '/m/prompts': 'prompts.view',
    '/m/schemas': 'schemas.view',
    '/m/serving': 'models.view',
    '/m/dataviz': 'visualization.view',
    '/m/analysis': 'visualization.view',
    '/m/generation': 'workflow.view',
    '/m/multimodal': 'workflow.view'
}

export function canOpenModule(path, project) {
    const route = path.replace(/\/$/, '')
    if (route === '/m/settings') return true
    if (route === '/m/materials' && project?.permissions?.includes('lineage.view')) return true
    const permission = modules[route]
    return Boolean(permission && project?.permissions?.includes(permission))
}

export function hasModule(project) {
    return Boolean(project?.permissions?.includes('project.storage')) ||
        Object.keys(modules).some(path => canOpenModule(path, project))
}

export const workspacePages = {
    reviews: { path: '/m/reviews', title: '人工评测', grants: ['reviews.manage', 'reviews.participate'] },
    exports: { path: '/m/data-exports', title: '数据导出', grants: ['datasets.export', 'reviews.export'] }
}

export function canOpenWorkspacePage(page, project) {
    return workspacePages[page]?.grants.some(permission => project?.permissions?.includes(permission)) ?? false
}

export function visibleWorkspacePages(project) {
    return Object.keys(workspacePages).filter(page => canOpenWorkspacePage(page, project))
}

export const teamManagementRoute = '/m/team-management'

export function canManageTeam(user, project) {
    return Boolean(user?.admin || project?.permissions?.includes('project.audit'))
}

const permissionLabels = {
    'workflow.edit': '工作流 · 编辑',
    'workflow.run': '工作流 · 运行和停止',
    'sources.view': '原始数据集 · 查看'
}

export function requireProjectPermissions(vm, ...permissions) {
    if (!vm.teamWorkspace) return true
    const granted = vm.teamWorkspace.project.value?.permissions ?? []
    const missing = permissions.filter(permission => !granted.includes(permission))
    if (!missing.length) return true
    const labels = missing.map(permission => permissionLabels[permission] || permission)
    vm.$barWarning(`权限不足。当前项目需要「${labels.join('」「')}」权限，请联系管理员授权。`, {status: 'warning'})
    return false
}

export function operationErrorMessage(error, fallback) {
    const data = error?.response?.data ?? error?.data ?? error
    return [data?.detail, data?.message, data?.msg, error?.message]
        .find(message => typeof message === 'string' && message.trim()) ?? fallback
}
