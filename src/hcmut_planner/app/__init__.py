"""Layer 5: HTTP application server, request schemas, FIFO queues, and session state."""

from __future__ import annotations

from .errors import (
    ALLOWED_METHODS,
    ERROR_CATALOG,
    ErrorSpec,
    PayloadTooLargeError,
    PublicDemoForbiddenError,
    load_deploy_updates,
    render_error_page,
)
from .queues import FifoScanQueue, FifoSolveGate, QueueFullError
from .radar_manager import SessionRadarManager
from .schemas import (
    CalendarExportRequest,
    CatalogFetchRequest,
    CustomCalendarBlock,
    EmptyRequest,
    ExportPlanRequest,
    FetchExtraCoursesRequest,
    LocalOpenDkmhHighlighterRequest,
    MonitorWebhookSetRequest,
    PlanVariantsRequest,
    RoadmapCheckSatRequest,
    ScanStartRequest,
    SolveRequest,
    WorkspaceLoadRequest,
    WorkspaceProgramRequest,
)
from .server import create_server, make_handler, run_web_server
from .session_runner import MybkSessionRunner
from .sse import stream_sse
from .state import AppState, SessionManager
from .workspace_store import WorkspaceStore

__all__ = [
    "ALLOWED_METHODS",
    "ERROR_CATALOG",
    "AppState",
    "CalendarExportRequest",
    "CatalogFetchRequest",
    "CustomCalendarBlock",
    "EmptyRequest",
    "ErrorSpec",
    "ExportPlanRequest",
    "FetchExtraCoursesRequest",
    "FifoScanQueue",
    "FifoSolveGate",
    "LocalOpenDkmhHighlighterRequest",
    "MonitorWebhookSetRequest",
    "MybkSessionRunner",
    "PayloadTooLargeError",
    "PlanVariantsRequest",
    "PublicDemoForbiddenError",
    "QueueFullError",
    "RoadmapCheckSatRequest",
    "ScanStartRequest",
    "SessionManager",
    "SessionRadarManager",
    "SolveRequest",
    "WorkspaceLoadRequest",
    "WorkspaceProgramRequest",
    "WorkspaceStore",
    "create_server",
    "load_deploy_updates",
    "make_handler",
    "render_error_page",
    "run_web_server",
    "stream_sse",
]
