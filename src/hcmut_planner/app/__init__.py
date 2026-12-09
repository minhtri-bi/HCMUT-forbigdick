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
from .state import AppState, SessionManager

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
    "PayloadTooLargeError",
    "PlanVariantsRequest",
    "PublicDemoForbiddenError",
    "QueueFullError",
    "RoadmapCheckSatRequest",
    "ScanStartRequest",
    "SessionManager",
    "SolveRequest",
    "WorkspaceLoadRequest",
    "WorkspaceProgramRequest",
    "create_server",
    "load_deploy_updates",
    "make_handler",
    "render_error_page",
    "run_web_server",
]
