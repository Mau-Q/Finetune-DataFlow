from fastapi import APIRouter, HTTPException, Query

from app.api.v1.resp import ok
from app.core.container import container
from app.services.data_library import LibraryError
from app.services.dataset_visibility import annotate_datasets, visible_drafts


router = APIRouter(tags=['visualization'])

EXECUTION_FIELDS = (
    'task_id', 'name', 'pipeline_id', 'pipeline_name', 'status',
    'created_at', 'started_at', 'completed_at', 'ended_at', 'executor_name', 'executor_type',
)


@router.get('/datasets')
def visualization_datasets():
    sources = [
        {key: record.get(key) for key in ('id', 'name', 'num_samples')}
        for record in annotate_datasets(container.dataset_registry.list())
        if record['is_visible']
    ]
    drafts = [
        {key: record.get(key) for key in ('id', 'name', 'row_count')}
        for record in visible_drafts(container.data_library.list_drafts())
    ]
    return ok({'sources': sources, 'drafts': drafts})


@router.get('/sources/{dataset_id}/preview')
def visualization_source_preview(dataset_id: str, limit: int = Query(20, ge=1, le=100)):
    source = container.dataset_registry.get(dataset_id)
    if not source or not annotate_datasets([source])[0]['is_visible']:
        raise HTTPException(404, '原始数据集不存在或未显示')
    try:
        return ok(container.dataset_registry.preview(dataset_id, limit))
    except FileNotFoundError as exc:
        raise HTTPException(404, '原始数据集文件不存在') from exc
    except ValueError as exc:
        raise HTTPException(422, '该原始数据集无法预览') from exc


@router.get('/drafts/{draft_id}/preview')
def visualization_draft_preview(draft_id: str, limit: int = Query(20, ge=1, le=100)):
    if not visible_drafts([{'id': draft_id}]):
        raise HTTPException(404, '生成数据集不存在或未显示')
    try:
        draft = container.data_library.get_draft(draft_id, 0, limit)
    except LibraryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return ok(draft['rows'])


@router.get('/analysis')
def visualization_analysis():
    return ok({
        'stats': container.task_registry.get_statistics(),
        'executions': [
            {key: record[key] for key in EXECUTION_FIELDS if key in record}
            for record in container.task_registry.list_executions()
        ],
        'pipeline_names': {record['id']: record['name'] for record in container.pipeline_registry.list_pipelines()},
    })
