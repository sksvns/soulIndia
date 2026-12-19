import logging
import re

from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.masterdata.models import BrandUploadConfig, DimBrand, DocumentType

from . import register_delete, storage
from .loader import DataAlterationNotPermitted, delete_by_filter, months_with_data, preview_delete
from .models import UploadBatch
from .order_loader import normalize_order_season
from .permissions import DjangoModelPermissionsIncludingView
from .serializers import UploadBatchSerializer
from .tasks import process_upload_batch

logger = logging.getLogger(__name__)

# .xlsb included alongside the plan's originally-specified CSV/XLSX/XLS --
# both real Killer/Pepe sample files turned out to actually be .xlsb
# (confirmed inspecting the real files during Day 0), which openpyxl can't
# read at all (see apps/ingestion/parsing.py).
ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".xlsb"}

UPLOAD_REQUEST_SERIALIZER = inline_serializer(
    "UploadCreateRequest",
    {
        "file": serializers.FileField(),
        "brand_code": serializers.CharField(help_text="e.g. KILLER, PEPE"),
        "product_line": serializers.CharField(help_text="e.g. menswear"),
        "document_type": serializers.ChoiceField(
            choices=DocumentType.choices,
            required=False,
            help_text=(
                "What kind of file this is. Omitted means tertiary sales, "
                "which is what every Phase 1 upload is."
            ),
        ),
        "season": serializers.CharField(
            required=False,
            help_text="Order sheets only, and required for them: the season, e.g. AW26.",
        ),
    },
)

FINANCIAL_YEAR_RE = re.compile(r"^\d{2}-\d{2}$")

DELETE_REQUEST_SERIALIZER = inline_serializer(
    "DeleteDataRequest",
    {
        "brand_code": serializers.CharField(help_text="e.g. KILLER, PEPE"),
        "product_line": serializers.CharField(help_text="e.g. menswear"),
        "financial_year": serializers.CharField(help_text="e.g. 25-26"),
        "months": serializers.CharField(help_text="comma-separated, 1-12, e.g. 1,2,3"),
    },
)

DELETE_PREVIEW_RESPONSE_SERIALIZER = inline_serializer(
    "DeletePreviewResponse",
    {
        "row_count": serializers.IntegerField(),
        "store_count": serializers.IntegerField(),
        "total_net_value": serializers.DecimalField(
            max_digits=16, decimal_places=2, allow_null=True
        ),
        "min_date": serializers.DateField(allow_null=True),
        "max_date": serializers.DateField(allow_null=True),
    },
)

DELETE_RESPONSE_SERIALIZER = inline_serializer(
    "DeleteDataResponse", {"deleted_count": serializers.IntegerField()}
)

MONTHS_WITH_DATA_RESPONSE_SERIALIZER = inline_serializer(
    "MonthsWithDataResponse",
    {
        "months": inline_serializer(
            "MonthWithData",
            {
                "month_no": serializers.IntegerField(),
                "month_name": serializers.CharField(),
                "row_count": serializers.IntegerField(),
                "quantity": serializers.IntegerField(),
            },
            many=True,
        ),
    },
)


def _parse_months(months_raw: str):
    """comma-separated month numbers -> a validated list[int], or an error
    Response. Shared by the months-with-data, preview, and delete views so
    "1,2,3" is parsed identically everywhere."""
    months = []
    for part in months_raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            month_no = int(part)
        except ValueError:
            return None, Response(
                {"detail": f"months must be comma-separated integers 1-12, got {part!r}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not 1 <= month_no <= 12:
            return None, Response(
                {"detail": f"months must be comma-separated integers 1-12, got {month_no}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        months.append(month_no)
    if not months:
        return None, Response(
            {"detail": "months is required (comma-separated, at least one)"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return months, None


def _resolve_brand_config_and_year(params):
    """brand_code + product_line + financial_year resolution shared by
    every Delete Data endpoint. Returns ((brand, product_line,
    financial_year), None) on success, or (None, error_response) on a
    request-shape problem."""
    brand_code = params.get("brand_code", "")
    product_line = params.get("product_line", "")
    financial_year = params.get("financial_year", "")

    if not brand_code or not product_line or not financial_year:
        return None, Response(
            {"detail": "brand_code, product_line and financial_year are all required"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not FINANCIAL_YEAR_RE.match(financial_year):
        return None, Response(
            {"detail": f"financial_year must look like '25-26', got '{financial_year}'"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    brand = get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)
    # Pinned to tertiary sales: Delete Data only ever removes fact_sales
    # rows, and without the pin this would raise MultipleObjectsReturned the
    # moment a brand has a second config for another document type.
    get_object_or_404(
        BrandUploadConfig,
        brand=brand,
        product_line=product_line,
        document_type=DocumentType.TERTIARY_SALES,
        active=True,
    )

    return (brand, product_line, financial_year), None


DELETABLE_TYPES = (
    DocumentType.TERTIARY_SALES,
    DocumentType.PRIMARY_PURCHASE,
    DocumentType.SECONDARY_SALES,
    DocumentType.ORDER,
)


def _delete_document_type(params):
    """Which kind of data a Delete Data request is about. Omitted means
    tertiary sales, so every existing caller is unchanged."""
    document_type = params.get("document_type") or DocumentType.TERTIARY_SALES
    if document_type not in DELETABLE_TYPES:
        return None, Response(
            {"detail": f"document_type must be one of {list(DELETABLE_TYPES)}"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return document_type, None


def _resolve_register_target(params, with_months: bool):
    """Registers: brand + financial_year (+ months). No product line -- a
    register's rows are the brand's whatever config loaded them."""
    brand_code = params.get("brand_code", "")
    financial_year = params.get("financial_year", "")
    if not brand_code or not financial_year:
        return None, Response(
            {"detail": "brand_code and financial_year are required"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not FINANCIAL_YEAR_RE.match(financial_year):
        return None, Response(
            {"detail": f"financial_year must look like '25-26', got '{financial_year}'"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    brand = get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)
    if not with_months:
        return (brand, financial_year, None), None
    months, error = _parse_months(params.get("months", ""))
    if error:
        return None, error
    return (brand, financial_year, months), None


def _resolve_order_target(params, with_season: bool):
    """Orders: brand (+ season)."""
    brand_code = params.get("brand_code", "")
    if not brand_code:
        return None, Response(
            {"detail": "brand_code is required"}, status=status.HTTP_400_BAD_REQUEST
        )
    brand = get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)
    season = normalize_order_season(params.get("season"))
    if with_season and not season:
        return None, Response(
            {"detail": "season is required to delete orders, e.g. AW26"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return (brand, season), None


def _resolve_delete_target(params):
    """Shared brand/product_line/financial_year/months resolution +
    validation for the Delete Data preview and delete endpoints -- both
    must scope to the exact same target, so they share one resolver rather
    than parsing independently and risking the two drifting apart.

    Returns (target, None) on success, where target is
    (brand, product_line, financial_year, months), or (None, error_response)
    on a request-shape problem.
    """
    resolved, error = _resolve_brand_config_and_year(params)
    if error:
        return None, error
    brand, product_line, financial_year = resolved

    months, error = _parse_months(params.get("months", ""))
    if error:
        return None, error

    return (brand, product_line, financial_year, months), None


def _intake_upload(request):
    """Shared file/brand/config validation + immutable raw-file storage for
    both the regular upload and backfill endpoints -- both now run the
    exact same load-good-report-bad processing (apps.ingestion.tasks.
    process_upload_batch); the only real difference left between the two
    endpoints is /backfill/'s Super-Admin permission requirement.

    Returns (batch, None) on success, or (None, error_response) on a
    request-shape problem (never touches the DB or storage in that case).
    """
    uploaded_file = request.FILES.get("file")
    brand_code = request.data.get("brand_code", "")
    product_line = request.data.get("product_line", "")
    # Omitted means tertiary sales: every Phase 1 client sends no such field,
    # and their uploads have to keep working untouched.
    document_type = request.data.get("document_type") or DocumentType.TERTIARY_SALES
    # An order sheet does not say which season it is for, and the season is
    # what a re-upload replaces, so it has to be named. Ignored otherwise.
    season = normalize_order_season(request.data.get("season"))

    if document_type not in DocumentType.values:
        return None, Response(
            {
                "detail": (
                    f"unknown document_type {document_type!r}; "
                    f"expected one of {sorted(DocumentType.values)}"
                )
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not uploaded_file or not brand_code or not product_line:
        return None, Response(
            {"detail": "file, brand_code and product_line are all required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    extension = (
        "." + uploaded_file.name.rsplit(".", 1)[-1].lower() if "." in uploaded_file.name else ""
    )
    if extension not in ALLOWED_EXTENSIONS:
        return None, Response(
            {
                "detail": (
                    f"unsupported file type '{extension}'; "
                    f"expected one of {sorted(ALLOWED_EXTENSIONS)}"
                )
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    brand = get_object_or_404(DimBrand, brand_code=brand_code.upper(), active=True)
    config = get_object_or_404(
        BrandUploadConfig,
        brand=brand,
        product_line=product_line,
        document_type=document_type,
        active=True,
    )

    if document_type == DocumentType.ORDER and not season:
        return None, Response(
            {"detail": "season is required for an order sheet, e.g. AW26"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    object_key = storage.build_upload_key(
        brand.brand_code, product_line, uploaded_file.name, document_type
    )
    storage.put(object_key, uploaded_file, content_type=uploaded_file.content_type)

    batch = UploadBatch.objects.create(
        brand=brand,
        config=config,
        uploaded_by=request.user,
        file_name=uploaded_file.name,
        object_key=object_key,
        status=UploadBatch.Status.RECEIVED,
        season=season if document_type == DocumentType.ORDER else None,
    )
    return batch, None


class UploadCreateView(APIView):
    """Intake only: stores the raw file immutably, creates the batch, and
    enqueues the worker. Never reads file contents -- parsing happens in the
    Celery task (Day 5+), matching the architecture's upload/worker split.
    """

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]
    parser_classes = [MultiPartParser]

    @extend_schema(request=UPLOAD_REQUEST_SERIALIZER, responses=UploadBatchSerializer)
    def post(self, request):
        batch, error = _intake_upload(request)
        if error:
            return error

        logger.info(
            "batch #%s: received %s for %s/%s from %s",
            batch.batch_id,
            batch.file_name,
            batch.brand.brand_code,
            batch.config.product_line,
            request.user.email,
        )
        process_upload_batch.delay(batch.batch_id)

        return Response(UploadBatchSerializer(batch).data, status=status.HTTP_201_CREATED)


class BackfillUploadView(APIView):
    """Historically a separate Super-Admin-only path for one-time backfill
    (apps.ingestion.backfill, ADR-0005); the regular /uploads/ endpoint now
    runs the exact same load-good-report-bad processing for every upload,
    so this endpoint is behaviorally identical to it today, just still
    gated behind ingestion.alter_existing_data (Super Admin). Kept as a
    distinct URL for anything already calling it directly rather than
    removed outright; a Data Inserter gets the same load-good-report-bad
    result from the regular /uploads/ endpoint without needing this
    permission at all.
    """

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]
    parser_classes = [MultiPartParser]

    @extend_schema(request=UPLOAD_REQUEST_SERIALIZER, responses=UploadBatchSerializer)
    def post(self, request):
        if not request.user.has_perm("ingestion.alter_existing_data"):
            return HttpResponseForbidden(
                "Backfill requires Super Admin access (ingestion.alter_existing_data)."
            )

        batch, error = _intake_upload(request)
        if error:
            return error

        logger.info(
            "batch #%s: backfill received %s for %s/%s from %s",
            batch.batch_id,
            batch.file_name,
            batch.brand.brand_code,
            batch.config.product_line,
            request.user.email,
        )
        process_upload_batch.delay(batch.batch_id)

        return Response(UploadBatchSerializer(batch).data, status=status.HTTP_201_CREATED)


class UploadDetailView(APIView):
    """Polled by the client to track batch progress."""

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]

    @extend_schema(responses=UploadBatchSerializer)
    def get(self, request, batch_id):
        batch = get_object_or_404(UploadBatch, pk=batch_id)
        return Response(UploadBatchSerializer(batch).data)


class ErrorReportDownloadView(APIView):
    """Downloads a batch's bad-rows CSV (row_no, field, value, reason) --
    set on any failed regular upload and on any backfill with rejected
    rows. 404 if this batch has no report (nothing ever failed)."""

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request, batch_id):
        batch = get_object_or_404(UploadBatch, pk=batch_id)
        if not batch.error_report_key:
            return Response(
                {"detail": "no error report for this batch"}, status=status.HTTP_404_NOT_FOUND
            )

        body = storage.get(batch.error_report_key).read()
        response = HttpResponse(body, content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="batch_{batch_id}_errors.csv"'
        return response


class MonthsWithDataView(APIView):
    """Every month within one brand + product_line + financial_year that
    has data, with its row count and quantity -- powers the Delete Data
    page's month checklist. Read-only, same permission as the preview
    endpoint below."""

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]

    @extend_schema(
        parameters=[
            OpenApiParameter("brand_code", str),
            OpenApiParameter("product_line", str),
            OpenApiParameter("financial_year", str, description="e.g. 25-26"),
        ],
        responses=MONTHS_WITH_DATA_RESPONSE_SERIALIZER,
    )
    def get(self, request):
        document_type, error = _delete_document_type(request.query_params)
        if error:
            return error
        if document_type == DocumentType.ORDER:
            target, error = _resolve_order_target(request.query_params, with_season=False)
            if error:
                return error
            seasons = register_delete.order_seasons_with_data(target[0])
            return Response(
                {
                    "seasons": [
                        {
                            "season": s["season__season_code"],
                            "row_count": s["row_count"],
                            "quantity": s["quantity"],
                        }
                        for s in seasons
                    ]
                }
            )
        if document_type in register_delete.REGISTER_TABLES:
            target, error = _resolve_register_target(request.query_params, with_months=False)
            if error:
                return error
            brand, financial_year, _ = target
            return Response(
                {
                    "months": register_delete.register_months_with_data(
                        document_type, brand, financial_year
                    )
                }
            )

        resolved, error = _resolve_brand_config_and_year(request.query_params)
        if error:
            return error
        brand, product_line, financial_year = resolved

        months = months_with_data(brand, product_line, financial_year)
        return Response(
            {
                "months": [
                    {
                        "month_no": m["date__month_no"],
                        "month_name": m["date__month_name"],
                        "row_count": m["row_count"],
                        "quantity": m["quantity"],
                    }
                    for m in months
                ]
            }
        )


class DeletePreviewView(APIView):
    """Read-only summary (row count, store count, total net value, date
    range) of what a Delete Data request would remove, combined across
    every month selected -- powers the confirmation dialog's preview.
    Never alters anything, so never audited (ADR-0003 audits alterations,
    not reads); still requires authentication and view-level permission,
    same as every other endpoint here.
    """

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]

    @extend_schema(
        parameters=[
            OpenApiParameter("brand_code", str),
            OpenApiParameter("product_line", str),
            OpenApiParameter("financial_year", str, description="e.g. 25-26"),
            OpenApiParameter("months", str, description="comma-separated, 1-12, e.g. 1,2,3"),
        ],
        responses=DELETE_PREVIEW_RESPONSE_SERIALIZER,
    )
    def get(self, request):
        document_type, error = _delete_document_type(request.query_params)
        if error:
            return error
        if document_type == DocumentType.ORDER:
            target, error = _resolve_order_target(request.query_params, with_season=True)
            if error:
                return error
            return Response(register_delete.preview_order_delete(*target))
        if document_type in register_delete.REGISTER_TABLES:
            target, error = _resolve_register_target(request.query_params, with_months=True)
            if error:
                return error
            return Response(register_delete.preview_register_delete(document_type, *target))

        target, error = _resolve_delete_target(request.query_params)
        if error:
            return error
        brand, product_line, financial_year, months = target

        preview = preview_delete(brand, product_line, financial_year, months)
        return Response(
            {
                "row_count": preview["row_count"],
                "store_count": preview["store_count"],
                "total_net_value": preview["total_net_value"],
                "min_date": preview["min_date"],
                "max_date": preview["max_date"],
            }
        )


class DeleteDataView(APIView):
    """Deletes every fact_sales row for one brand + product_line +
    financial_year + one or more months (the Delete Data page), across
    however many upload batches loaded into those slices.

    Gated and audited exactly like batch rollback (ADR-0003):
    `delete_by_filter` itself decides allow/block and writes the audit
    record, so this view never short-circuits on permission before that
    happens -- an unauthorized attempt still has to show up in the audit
    trail, not just get a plain 403 with nothing recorded.
    """

    queryset = UploadBatch.objects.all()
    permission_classes = [DjangoModelPermissionsIncludingView]

    @extend_schema(request=DELETE_REQUEST_SERIALIZER, responses=DELETE_RESPONSE_SERIALIZER)
    def post(self, request):
        document_type, error = _delete_document_type(request.data)
        if error:
            return error
        if document_type != DocumentType.TERTIARY_SALES:
            return self._delete_register_or_orders(request, document_type)

        target, error = _resolve_delete_target(request.data)
        if error:
            return error
        brand, product_line, financial_year, months = target

        try:
            deleted_count = delete_by_filter(
                brand, product_line, financial_year, months, request.user
            )
        except DataAlterationNotPermitted as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        logger.info(
            "user %s deleted %s fact_sales row(s) for %s/%s FY%s months=%s",
            request.user.email,
            deleted_count,
            brand.brand_code,
            product_line,
            financial_year,
            months,
        )
        return Response({"deleted_count": deleted_count})

    def _delete_register_or_orders(self, request, document_type):
        """Same gate and audit as sell-through: register_delete decides
        allow/block and records the attempt either way."""
        if document_type == DocumentType.ORDER:
            target, error = _resolve_order_target(request.data, with_season=True)
            if error:
                return error
            delete = lambda: register_delete.delete_orders(*target, request.user)  # noqa: E731
        else:
            target, error = _resolve_register_target(request.data, with_months=True)
            if error:
                return error
            delete = lambda: register_delete.delete_registers(  # noqa: E731
                document_type, *target, request.user
            )
        try:
            deleted_count = delete()
        except DataAlterationNotPermitted as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        logger.info(
            "user %s deleted %s %s row(s) for %s: %s",
            request.user.email,
            deleted_count,
            document_type,
            target[0].brand_code,
            target[1:],
        )
        return Response({"deleted_count": deleted_count})
