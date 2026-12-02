"""Atomic per-task merges for API and worker processes."""
import glob
from pathlib import Path

from app.services.resource_store import ResourceStore


def _auto_export_literature(task_registry_path, task_id, task):
    try:
        output = task.setdefault('output', {})
        if output.get('literature_export'):
            return
        operators = (task.get('pipeline_config') or {}).get('operators', [])
        if not any('papers552-generation.jsonl' in str(op) for op in operators):
            return
        base = Path(task_registry_path).resolve().parent.parent
        pattern = str(base / 'cache_local' / f'{task_id}_output' / 'dataflow_cache_step_step*.jsonl')
        files = glob.glob(pattern)
        if not files:
            return
        files.sort(key=lambda item: int(item.rsplit('step_step', 1)[-1].split('.', 1)[0]))
        step = Path(files[-1])
        if step.stat().st_size <= 1:
            return
        import pandas as pd
        from app.services.literature_export import export_literature_train
        frame = pd.read_json(step, lines=True)
        if frame.empty:
            return
        task_path, latest_path, count = export_literature_train(frame, task_id)
        output['literature_export'] = {
            'path': str(task_path),
            'latest': str(latest_path),
            'count': count,
        }
        task['output'] = output
    except Exception:
        pass


def patch_task(path, task_id, updates=None, partial_output=None, create=False):
    with ResourceStore(path).writing() as data:
        tasks = data.setdefault('tasks', {})
        if task_id not in tasks and not create:
            return None
        task = tasks.setdefault(task_id, {})
        if task.get('status') == 'cancelled':
            return dict(task)
        task.update(updates or {})
        if partial_output:
            task.setdefault('output', {}).update(partial_output)
        if task.get('status') == 'completed':
            _auto_export_literature(path, task_id, task)
        return dict(task)


def fail_submission(path, task_id, error):
    """Persist one terminal submission failure without copying credentials into history."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    return patch_task(path, task_id, {'status': 'failed', 'completed_at': now,
                                     'finished_at': now,
                                    }, partial_output={'error': f'任务提交失败: {type(error).__name__}'})
