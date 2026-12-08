"""Authenticated shell and external-agent entry points share one workbench contract."""
import json
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from app import export_registry
from app.core.db import session_scope
from app.core.report_response import report_response
from app.core.errors import MustReportError
from app.core.identity import current_operator
from app.mod06_proc import workbench
from app.mod06_proc.domain import normalize_ym
from app.mod02_i8 import service as i8_service
from app.mod01_projects import service as project_service

router = APIRouter(tags=['mechanical-workbench'])


@router.get('/api/m06/workbench/page')
def get_page_state(request: Request, ym: str = ''):
    with session_scope() as session:
        return report_response(request, session, lambda: workbench.page_state(session, ym), scope=ym)


@router.get('/api/m06/workbench/reconciliation')
def get_reconciliation(request: Request, as_of: str = ''):
    with session_scope() as session:
        return report_response(request, session, lambda: workbench.reconciliation_state(session, as_of), scope=as_of)


def report_snapshot(ym, projects):
    ym = normalize_ym(ym)
    if not ym:
        raise MustReportError('请选择有效报表月份')
    try:
        selected = json.loads(projects) if projects.startswith('[') else projects.split(',')
    except (ValueError, TypeError) as exc:
        raise MustReportError('项目选择无法识别，请重新选择') from exc
    if not isinstance(selected, list) or not selected or any(not isinstance(p, str) for p in selected):
        raise MustReportError('请至少选择一个项目')
    selected = list(dict.fromkeys(selected))
    with session_scope() as session:
        for warehouse in selected:
            workbench.warehouse(session, warehouse)
        data = workbench.snapshot(session, ym, selected)
    order = {warehouse: i for i, warehouse in enumerate(selected)}
    data['projects'].sort(key=lambda row: order[row['warehouse']])
    return data


@router.get('/api/m06/workbench/export')
def export_report(ym: str = '', projects: str = ''):
    output = export_registry.get('service').EXPORT_ROOT
    data = report_snapshot(ym, projects)
    path = export_registry.get('mechanical').export(data, output)
    return FileResponse(path, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        filename=path.name, headers={'X-Export-Filename': quote(path.name)})


@router.post('/api/m06/workbench/notice-matches')
def create_notice_match(payload: dict):
    with session_scope() as session:
        return workbench.create_notice_match(session, payload)


@router.delete('/api/m06/workbench/notice-matches/{group_id}')
def undo_notice_match(group_id: int, warehouse: str):
    with session_scope() as session:
        return workbench.undo_notice_match(session, warehouse, group_id)


@router.post('/api/m06/workbench/month-offsets')
def create_month_offset(payload: dict):
    with session_scope() as session:
        return workbench.create_month_offset(session, payload)


@router.delete('/api/m06/workbench/month-offsets/{offset_id}')
def undo_month_offset(offset_id: int, warehouse: str | None = None):
    with session_scope() as session:
        return workbench.undo_month_offset(session, offset_id, warehouse)


@router.post('/api/m06/workbench/{name}')
def perform_action(name: str, payload: dict, request: Request):
    if name == 'i8-fetch':
        from app.mod06_proc.workbench_i8 import read_preview
        from app.core.session import current_name
        from app.mod02_i8.client import I8OnlineConflictError
        from app.mod02_i8.session_policy import unified_i8_session

        request_id = payload.get('request_id', '')
        if not isinstance(payload.get('kick_token', ''), str):
            raise MustReportError('i8 下线确认无效，请重新发起操作。')
        started, operator = datetime.now(), current_operator()
        with unified_i8_session(payload, owner=current_name(), operation="m06.workbench.i8-fetch",
                                scope={"request_id": request_id}):
            try:
                with session_scope() as session:
                    current = workbench.state(session)
                    previous = {}
                    for snapshot in current['i8']:
                        ids = ({snapshot['projectId']} if snapshot.get('projectId') else {
                            row['projectId'] for rows in snapshot.get('sources', {}).values()
                            for row in rows if row.get('projectId')})
                        previous[snapshot['warehouse']] = ids
                    projects = project_service.all_projects(session)
                incoming = read_preview(projects, previous)
                incoming['request_id'] = request_id
                with session_scope() as session:
                    result = workbench.action(session, 'i8-preview', incoming, operator)
                    count = sum(incoming['counts'].values())
                    run = i8_service.save_run_record(session, run_type='fetch', target='机械费三类来源（当前累计）',
                        status='success', total_count=count, success_count=count, operator=operator,
                        detail={'counts': incoming['counts'], 'preview_id': result['preview_id']}, started_at=started)
                    run_id = run.id
                return {**result, 'counts': incoming['counts'], 'run_record_id': run_id}
            except I8OnlineConflictError:
                raise
            except Exception as exc:
                # A failed preview transaction must not erase its execution record.
                with session_scope() as session:
                    i8_service.save_run_record(session, run_type='fetch', target='机械费三类来源（当前累计）',
                        status='failed', error_message=str(exc), operator=operator, started_at=started)
                raise
    with session_scope() as session:
        return workbench.action(session, name, payload, current_operator())
