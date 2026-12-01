from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import visualization
from app.services import dataset_visibility


def test_visualization_only_returns_visible_datasets_and_summary_fields(monkeypatch):
    sources = {
        'source': {'id': 'source', 'name': 'Source', 'num_samples': 6, 'root': '/private/source'},
        'hidden-source': {'id': 'hidden-source', 'name': 'Hidden source'},
    }
    drafts = [
        {'id': 'draft', 'name': 'Draft', 'row_count': 4, 'file_path': '/private/draft'},
        {'id': 'hidden-draft', 'name': 'Hidden draft'},
    ]
    monkeypatch.setattr(dataset_visibility, 'visibility_settings', lambda: {
        'hidden_dataset_ids': ['hidden-source'], 'hidden_draft_ids': ['hidden-draft'],
    })
    monkeypatch.setattr(visualization, 'container', SimpleNamespace(
        dataset_registry=SimpleNamespace(
            list=lambda: list(sources.values()), get=sources.get,
            preview=lambda source_id, limit: [{'source': source_id}] * limit,
        ),
        data_library=SimpleNamespace(
            list_drafts=lambda: drafts,
            get_draft=lambda draft_id, offset, limit: {'rows': [{'draft': draft_id}] * limit},
        ),
        task_registry=SimpleNamespace(
            get_statistics=lambda: {'completed': 1},
            list_executions=lambda: [{'task_id': 'task', 'status': 'completed', 'logs': ['private']}],
        ),
        pipeline_registry=SimpleNamespace(list_pipelines=lambda: [
            {'id': 'pipeline', 'name': 'Workflow', 'config': {'file_path': '/private/pipeline'}},
        ]),
    ))
    app = FastAPI()
    app.include_router(visualization.router, prefix='/visualization')
    with TestClient(app) as client:
        data = client.get('/visualization/datasets').json()['data']
        assert data == {
            'sources': [{'id': 'source', 'name': 'Source', 'num_samples': 6}],
            'drafts': [{'id': 'draft', 'name': 'Draft', 'row_count': 4}],
        }
        for kind, key in (('sources', 'source'), ('drafts', 'draft')):
            path = f'/visualization/{kind}'
            assert client.get(f'{path}/{key}/preview?limit=2').json()['data'] == [{key: key}] * 2
            assert client.get(f'{path}/{key}/preview?limit=101').status_code == 422
            assert client.get(f'{path}/hidden-{key}/preview').status_code == 404
        assert client.get('/visualization/analysis').json()['data'] == {
            'stats': {'completed': 1},
            'executions': [{'task_id': 'task', 'status': 'completed'}],
            'pipeline_names': {'pipeline': 'Workflow'},
        }
