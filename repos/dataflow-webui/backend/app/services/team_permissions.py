"""Project capabilities exposed to administrators and enforced by the gateway."""
GROUPS = {
    '工作流': {'workflow.view': '查看', 'workflow.edit': '编辑', 'workflow.run': '运行和停止'},
    '模型训练': {'training.view': '查看', 'training.edit': '配置训练计划', 'training.run': '发起', 'training.stop': '停止', 'training.host': '管理训练环境', 'training.transfer': '导入或下载训练包'},
    '原始数据集': {'sources.view': '查看', 'sources.import': '导入', 'sources.edit': '编辑', 'sources.delete': '删除'},
    '生成数据集': {'datasets.view': '查看', 'datasets.edit': '编辑', 'datasets.publish': '发布', 'datasets.export': '导出'},
    '协作与人工测评': {'lineage.view': '查看来源与生成情况', 'reviews.participate': '参与评测', 'reviews.manage': '管理评测批次与分配任务', 'reviews.export': '导出评测明细'},
    'Prompt 模板': {'prompts.view': '查看', 'prompts.edit': '编辑'},
    'JSON Schema': {'schemas.view': '查看', 'schemas.edit': '编辑'},
    '模型服务': {'models.view': '查看', 'models.call': '测试调用', 'models.manage': '管理服务'},
    '数据可视化': {'visualization.view': '访问可视化页面'},
    '项目': {'project.audit': '查看项目审计', 'project.storage': '管理结果存储'},
}
ALL = frozenset(key for group in GROUPS.values() for key in group)
TEMPLATES = {
    '仅评测': ['reviews.participate'],
    '只读': ['workflow.view', 'sources.view', 'datasets.view', 'visualization.view'],
    '数据开发': ['workflow.edit', 'workflow.run', 'sources.import', 'datasets.edit', 'prompts.edit', 'schemas.edit', 'models.view', 'lineage.view', 'reviews.manage'],
}
MANAGEMENT = {'training.host', 'models.manage', 'models.call', 'project.audit'}
LEGACY = {'manage', 'develop', 'review'}


def canonical_grants(grants):
    grants = set(grants)
    if 'reviews.assign' in grants:
        grants.remove('reviews.assign')
        grants.add('reviews.manage')
    return grants


def effective(grants):
    grants = canonical_grants(grants)
    result = grants & ALL
    if 'manage' in grants or 'develop' in grants:
        result.update(ALL - {'reviews.participate'})
        if 'manage' not in grants:
            result.difference_update(MANAGEMENT)
    if 'review' in grants:
        result.add('reviews.participate')
    for permission in tuple(result):
        view = permission.split('.')[0] + '.view'
        if view in ALL:
            result.add(view)
    return result


def required_permissions(route, method):
    """Return acceptable grants for an inventoried API route."""
    path = route.removeprefix('/api/v1/').strip('/')
    root, _, resource = path.partition('/')
    read = method in {'GET', 'HEAD'}
    if root == 'visualization':
        return {'visualization.view'} if read else set()
    if root == 'team-data':
        if resource == 'sources':
            return {'lineage.view'}
        if resource.startswith('exports'):
            return {'datasets.export', 'reviews.export'}
        if resource.startswith('reviews'):
            if read:
                grants = {'reviews.manage', 'reviews.participate'}
                return grants | {'reviews.export'} if resource == 'reviews' else grants
            if resource == 'reviews/{bid}/claim':
                return {'reviews.participate'}
            if resource.endswith('/{operation}'):
                return {'reviews.manage', 'reviews.participate'}
        return {'reviews.manage'}
    if root in {'datasets', 'library'}:
        if resource.startswith('drafts'):
            if read and resource == 'drafts':
                return {'datasets.view', 'reviews.manage'}
            return {'datasets.view' if read else 'datasets.edit'}
        if resource == 'materials' and read:
            return {'sources.view', 'datasets.view'}
        if resource.endswith('/file') and resource.startswith('materials/'):
            return {'sources.view', 'datasets.view'}
        if read:
            return {'sources.view'}
        if method == 'DELETE':
            return {'sources.delete'}
        return {'sources.edit' if method in {'PUT', 'PATCH'} else 'sources.import'}
    if root == 'generation':
        if resource.endswith('/publish'):
            return {'datasets.publish'}
        if resource.endswith('/download'):
            return {'datasets.export'}
        if resource.endswith('/releases'):
            return {'datasets.view', 'reviews.manage'}
        if resource.startswith(('drafts/', 'releases/')) or resource.endswith('/collect'):
            return {'datasets.edit'}
        return {'workflow.view' if read else 'workflow.run' if resource.endswith(('/submit', '/retry')) else 'workflow.edit'}
    if root == 'training':
        if resource.startswith('host'):
            return {'training.host'}
        if resource.startswith(('backups', 'bundles')) and resource != 'bundles':
            return {'training.transfer'}
        if resource == 'start':
            return {'training.run'}
        if resource.endswith('/stop'):
            return {'training.stop'}
        return {'training.view' if read or resource == 'compare' else 'training.edit'}
    if root in {'prompts', 'json_schemas'}:
        group = 'prompts' if root == 'prompts' else 'schemas'
        return {group + ('.view' if read or resource in {'validate', 'builtin-preview', 'user/preview'} else '.edit')}
    if root == 'serving':
        return {'models.view' if read else 'models.call' if resource.endswith('/test') else 'models.manage'}
    if root == 'tasks':
        if resource.endswith('/download'):
            return {'datasets.export'}
        if resource.endswith('/collect'):
            return {'datasets.edit'}
        if resource == 'result-storage' and read:
            return {'workflow.view', 'project.storage'}
        if resource == 'result-storage/check':
            return {'workflow.run', 'project.storage'}
        if resource.startswith('result-storage') and not read:
            return {'project.storage'}
        return {'workflow.view' if read else 'workflow.run'}
    if root in {'pipelines', 'operators', 'multimodal', 'assistant'}:
        if resource.endswith('/submit') or root == 'assistant':
            return {'workflow.run'}
        return {'workflow.view' if read else 'workflow.edit'}
    return set()
